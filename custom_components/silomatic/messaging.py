"""Show a text on the screens that are playing.

The notify entities and the ``send_message`` action both send through here, so
a message is checked, sent and reported in one way.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
import time
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util.hass_dict import HassKey

from .api import (
    SiloClient,
    SiloConflictError,
    SiloError,
    SiloNotFoundError,
    SiloPermissionError,
)
from .const import DOMAIN
from .coordinator import SilomaticConfigEntry
from .hub import Capability, SiloHub
from .models import SiloSession

ACTION_MESSAGE = "message"
#: Length limits of the message operation in the API contract.
MAX_MESSAGE_LENGTH = 2048
MAX_TITLE_LENGTH = 256

#: Seconds in which the same message to the same session counts as one. A
#: profile and a device can stand for one screen, and a call that targets an
#: area reaches both. Only a message that was delivered counts: one that failed
#: may be tried again at once.
DUPLICATE_WINDOW = 2.0
#: What the server calls the refusal of a command identity that was used before.
CODE_IDENTITY_REUSED = "idempotency_conflict"

#: What makes two sends the same: entry id, session id, message and title.
type _SendKey = tuple[str, str, str, str | None]


@dataclass(slots=True)
class _Send:
    """One message on its way to one session, or just delivered."""

    #: Ends with the server's receipt, or with the error that prevented one.
    task: asyncio.Task[dict[str, Any] | SiloError]
    finished_at: float | None = None

    def is_over(self, now: float) -> bool:
        """Whether the same text sent now would be a new message."""
        return self.finished_at is not None and now - self.finished_at >= DUPLICATE_WINDOW


DATA_SENDS: HassKey[dict[_SendKey, _Send]] = HassKey(f"{DOMAIN}_message_sends")


@dataclass(frozen=True, slots=True)
class MessageResult:
    """What became of a message to one or more sessions."""

    #: Sessions the message was sent to.
    addressed: int = 0
    #: Sessions for which the server returned a receipt.
    accepted: int = 0
    #: Sessions whose player confirmed that it received the message.
    acknowledged: int = 0
    errors: tuple[SiloError, ...] = ()

    @property
    def failed(self) -> bool:
        """Whether there were sessions and none of them could be sent the message."""
        return self.addressed > 0 and self.accepted == 0

    def raise_if_failed(self) -> None:
        """Raise the first error when no session could be sent the message."""
        if self.failed:
            raise command_error(self.errors[0]) from self.errors[0]

    def as_response(self) -> dict[str, Any]:
        """Describe the result in the response of an action."""
        status = "failed" if self.failed else "sent" if self.addressed else "no_session"
        response: dict[str, Any] = {
            "status": status,
            "sessions": self.addressed,
            "accepted": self.accepted,
            "acknowledged": self.acknowledged,
        }
        if self.failed:
            error = command_error(self.errors[0])
            response["error"] = str(error)
            # The text is English and may change. This is for code to compare.
            response["error_code"] = error.translation_key
        return response


def command_error(err: SiloError) -> HomeAssistantError:
    """Turn the failure of a session command into the error the user is shown."""
    placeholders: dict[str, str] | None = None
    if isinstance(err, SiloConflictError) and err.latest_sequence is not None:
        # The refusal names a newer command, which the session got first.
        key = "command_superseded"
    elif isinstance(err, SiloConflictError) and err.code != CODE_IDENTITY_REUSED:
        key = "no_live_control"
    elif isinstance(err, SiloNotFoundError):
        key = "session_gone"
    elif isinstance(err, SiloPermissionError):
        key = "control_denied"
    else:
        key, placeholders = "command_failed", {"error": str(err)}
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


def no_session_error(entity_id: str) -> ServiceValidationError:
    """Say that nothing plays on the target of a command."""
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="no_session",
        translation_placeholders={"entity": entity_id},
    )


def messages_available(hub: SiloHub) -> bool:
    """Whether the server takes messages from the configured keys."""
    if not hub.has(Capability.CONTROL):
        return False
    # An empty list means that the server did not say what it accepts.
    return not hub.control_actions or ACTION_MESSAGE in hub.control_actions


def _checked_text(message: str, title: str | None) -> tuple[str, str | None]:
    """Strip a message and its title and refuse what the server would refuse."""
    message = message.strip()
    title = (title or "").strip() or None
    if not message:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="message_empty")
    for text, limit, key in (
        (message, MAX_MESSAGE_LENGTH, "message_too_long"),
        (title or "", MAX_TITLE_LENGTH, "title_too_long"),
    ):
        if len(text) > limit:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=key,
                translation_placeholders={"length": str(len(text)), "limit": str(limit)},
            )
    return message, title


async def _async_deliver(
    client: SiloClient, session_id: str, message: str, title: str | None
) -> dict[str, Any] | SiloError:
    """Send to one session. The error is returned, because several callers may share it."""
    try:
        return await client.session_command(
            session_id, ACTION_MESSAGE, message=message, title=title
        )
    except SiloError as err:
        return err


def _start_send(
    hass: HomeAssistant,
    entry: SilomaticConfigEntry,
    session_id: str,
    message: str,
    title: str | None,
) -> asyncio.Task[dict[str, Any] | SiloError]:
    """Send to one session, or join the same send that is under way or just arrived."""
    sends = hass.data.setdefault(DATA_SENDS, {})
    now = time.monotonic()
    # Tidied on use: a timer would only be one more thing to cancel on unload.
    for key in [key for key, send in sends.items() if send.is_over(now)]:
        del sends[key]

    key = (entry.entry_id, session_id, message, title)
    if (known := sends.get(key)) is not None:
        return known.task
    client = entry.runtime_data.hub.client(Capability.CONTROL)
    # A task of its own: a caller that is cancelled must not take the send
    # away from the others that wait for it.
    send = _Send(
        hass.async_create_task(
            _async_deliver(client, session_id, message, title), name=f"{DOMAIN} message"
        )
    )

    def finished(task: asyncio.Task[dict[str, Any] | SiloError]) -> None:
        send.finished_at = time.monotonic()
        try:
            delivered = isinstance(task.result(), dict)
        except (asyncio.CancelledError, Exception):
            delivered = False
        if not delivered and sends.get(key) is send:
            # Those who wait for this send share its failure. The next one
            # is a new try.
            del sends[key]

    send.task.add_done_callback(finished)
    sends[key] = send
    return send.task


async def async_send_message(
    hass: HomeAssistant,
    entry: SilomaticConfigEntry,
    sessions: Iterable[SiloSession],
    message: str,
    title: str | None = None,
) -> MessageResult:
    """Show a message in each of the sessions.

    Raises for a text or a server that rules the message out. A session that
    could not be reached is part of the result, for the caller to judge.
    """
    message, title = _checked_text(message, title)
    if not messages_available(entry.runtime_data.hub):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="messages_unavailable",
            translation_placeholders={"server": entry.title},
        )
    tasks = [
        _start_send(hass, entry, session_id, message, title)
        for session_id in dict.fromkeys(session.session_id for session in sessions)
    ]
    if not tasks:
        return MessageResult()
    # All at once: a player that stays silent holds its answer back for seconds.
    await asyncio.wait(tasks)
    outcomes = [task.result() for task in tasks]
    errors = tuple(outcome for outcome in outcomes if isinstance(outcome, SiloError))
    return MessageResult(
        addressed=len(outcomes),
        accepted=len(outcomes) - len(errors),
        acknowledged=sum(
            isinstance(outcome, dict) and outcome.get("delivery") == "acknowledged"
            for outcome in outcomes
        ),
        errors=errors,
    )


async def async_send_to_target(
    hass: HomeAssistant,
    entry: SilomaticConfigEntry,
    entity_id: str,
    sessions: Iterable[SiloSession],
    message: str,
    title: str | None = None,
) -> None:
    """Show a message to one profile or on one device, and raise when that fails."""
    result = await async_send_message(hass, entry, sessions, message, title)
    if not result.addressed:
        raise no_session_error(entity_id)
    result.raise_if_failed()
