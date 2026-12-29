"""Client for the Silo realtime events socket.

Protocol (``silo.events.v2``):

1. ``POST /events/ws-ticket`` mints a single-use ticket that lives 30 seconds.
2. The socket is opened offering exactly two subprotocols, the protocol name
   and ``silo.ticket.<ticket>``. Credentials never travel in the URL.
3. The server greets with ``hello``, confirms the channel selection with
   ``subscribed`` and then sends ``snapshot`` and ``event`` frames.

Delivery is at most once and nothing is replayed, so a consumer re-reads its
state after every subscription. This module does not import Home Assistant.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
import json
import logging
import random
import time
from typing import Any, Final

import aiohttp

from .api import (
    EVENTS_PROTOCOL,
    SiloAuthError,
    SiloClient,
    SiloConnectionError,
    SiloError,
    SiloPermissionError,
    SiloRateLimitError,
    SiloUnavailableError,
)

_LOGGER = logging.getLogger(__name__)

CLOSE_ACCESS_CHANGED: Final = 4001
CLOSE_CREDENTIAL_INVALID: Final = 4002
CLOSE_LIFETIME_ENDED: Final = 4003
CLOSE_AUTHORITY_UNAVAILABLE: Final = 4004

BACKOFF_MIN: Final = 1.0
BACKOFF_MAX: Final = 30.0
RETRY_AFTER_CAP: Final = 60.0
AUTHORITY_WAIT: Final = 5.0
#: A connection that lived at least this long may be replaced at once.
STABLE_SECONDS: Final = 5.0


class RealtimeStop(StrEnum):
    """Why the client gave up for good."""

    CREDENTIAL = "credential"
    #: The server refused to mint a ticket for this key.
    FORBIDDEN = "forbidden"
    #: The key opens the socket, but none of the wanted channels is for it.
    NO_CHANNELS = "no_channels"


FrameHandler = Callable[[dict[str, Any]], None]
StateHandler = Callable[[bool, frozenset[str]], None]
StopHandler = Callable[[RealtimeStop], None]
AccessHandler = Callable[[], None]


@dataclass(slots=True)
class _Outcome:
    """How one connection attempt ended."""

    close_code: int | None = None
    greeted_at: float | None = None
    access_changed: bool = False
    no_channels: bool = False


def backoff_delay(backoff: float) -> float:
    """Take up to half of a wait off at random, so clients do not reconnect in step."""
    return backoff * (1 - random.random() / 2)  # noqa: S311


class SiloRealtime:
    """Keep one events socket open and hand its frames to callbacks."""

    def __init__(
        self,
        client: SiloClient,
        channels: Iterable[str],
        *,
        on_frame: FrameHandler,
        on_state: StateHandler,
        on_stopped: StopHandler | None = None,
        on_access_changed: AccessHandler | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Prepare a socket for the given channels.

        ``on_access_changed`` is called once for every connection the server
        ends because the access of the key changed. The loop itself goes on.
        """
        self._client = client
        self._channels = tuple(dict.fromkeys(channels))
        self._on_frame = on_frame
        self._on_state = on_state
        self._on_stopped = on_stopped
        self._on_access_changed = on_access_changed
        self._sleep = sleep
        self._clock = clock
        self._connected = False
        self._accepted: frozenset[str] = frozenset()
        self.stopped: RealtimeStop | None = None

    @property
    def connected(self) -> bool:
        """Whether the server confirmed a subscription on the open socket."""
        return self._connected

    @property
    def channels(self) -> frozenset[str]:
        """Channels the server accepted on the open socket."""
        return self._accepted

    async def run(self) -> None:
        """Connect, listen and reconnect until cancelled or refused for good."""
        backoff = BACKOFF_MIN
        while True:
            outcome = _Outcome()
            wait: float | None = None
            try:
                ticket = (await self._client.events_ticket()).get("ticket")
                if not isinstance(ticket, str) or not ticket:
                    raise SiloConnectionError("the server returned no events ticket")
                await self._listen(ticket, outcome)
            except SiloAuthError:
                return self._stop(RealtimeStop.CREDENTIAL)
            except SiloPermissionError:
                return self._stop(RealtimeStop.FORBIDDEN)
            except (SiloRateLimitError, SiloUnavailableError) as err:
                _LOGGER.debug("Silo refused an events ticket: %s", err)
                if err.retry_after is not None:
                    # Never sooner than the server asks for, within reason.
                    wait = max(backoff_delay(backoff), min(float(err.retry_after), RETRY_AFTER_CAP))
                    backoff = min(backoff * 2, BACKOFF_MAX)
            except (SiloError, aiohttp.ClientError, TimeoutError, OSError) as err:
                _LOGGER.debug("Silo events socket failed: %s", str(err) or type(err).__name__)
            except BaseException:
                # Cancelled (the entry unloads) or a bug: the socket is gone,
                # but nobody is left to hear about it.
                self._connected = False
                self._accepted = frozenset()
                raise
            self._set_state(False)

            if outcome.close_code == CLOSE_CREDENTIAL_INVALID:
                return self._stop(RealtimeStop.CREDENTIAL)
            if outcome.no_channels:
                return self._stop(RealtimeStop.NO_CHANNELS)
            access_changed = outcome.access_changed or outcome.close_code == CLOSE_ACCESS_CHANGED
            if access_changed:
                self._report_access_changed()
            lived = 0.0
            if outcome.greeted_at is not None:
                # A connection that was greeted starts the next backoff afresh.
                backoff = BACKOFF_MIN
                lived = self._clock() - outcome.greeted_at
            replace_now = access_changed or outcome.close_code == CLOSE_LIFETIME_ENDED
            if replace_now and lived >= STABLE_SECONDS:
                continue
            if outcome.close_code == CLOSE_AUTHORITY_UNAVAILABLE:
                wait = AUTHORITY_WAIT
            if wait is None:
                wait = backoff_delay(backoff)
                backoff = min(backoff * 2, BACKOFF_MAX)
            await self._sleep(wait)

    async def _listen(self, ticket: str, outcome: _Outcome) -> None:
        """Read one connection until it closes."""
        async with self._client.connect_events(ticket, self._channels) as socket:
            if socket.protocol != EVENTS_PROTOCOL:
                raise SiloConnectionError(
                    f"the server selected an unexpected protocol: {socket.protocol!r}"
                )
            async for message in socket:
                if message.type is aiohttp.WSMsgType.TEXT:
                    if await self._handle(socket, message.data, outcome):
                        break
                elif message.type is aiohttp.WSMsgType.ERROR:
                    break
            if not socket.closed:
                await socket.close()
            outcome.close_code = socket.close_code

    async def _handle(
        self, socket: aiohttp.ClientWebSocketResponse, raw: str, outcome: _Outcome
    ) -> bool:
        """Process one text frame. Return True to end the connection."""
        try:
            frame = json.loads(raw)
        except ValueError:
            return False
        if not isinstance(frame, dict):
            return False
        kind = frame.get("type")
        if kind == "hello":
            outcome.greeted_at = self._clock()
            available = frame.get("available_channels")
            wanted = list(self._channels)
            if isinstance(available, list):
                wanted = [channel for channel in self._channels if channel in available]
                if not wanted:
                    # This key will never be given what was asked for.
                    outcome.no_channels = True
                    return True
                if len(wanted) < len(self._channels):
                    _LOGGER.debug(
                        "Silo offers this key only these of the wanted channels: %s", wanted
                    )
            if frame.get("required_action") == "subscribe":
                await socket.send_json({"type": "subscribe", "channels": wanted})
        elif kind == "subscribed":
            accepted = frozenset(
                channel for channel in frame.get("channels") or [] if isinstance(channel, str)
            )
            if frame.get("rejected"):
                _LOGGER.debug("Silo rejected channels: %s", frame.get("rejected"))
            self._set_state(bool(accepted), accepted)
        elif kind in ("event", "snapshot"):
            channel = frame.get("channel")
            if isinstance(channel, str) and channel not in self._accepted:
                # A frame for a channel proves the subscription even if the
                # confirmation was missed.
                self._set_state(True, self._accepted | {channel})
            self._dispatch(frame)
        elif kind == "access_changed":
            outcome.access_changed = True
            return True
        elif kind == "error":
            _LOGGER.debug("Silo events socket reported an error: %s", frame)
        return False

    def _dispatch(self, frame: dict[str, Any]) -> None:
        try:
            self._on_frame(frame)
        except Exception:
            _LOGGER.exception("Unhandled error while processing a Silo event")

    def _set_state(self, connected: bool, channels: frozenset[str] = frozenset()) -> None:
        if connected == self._connected and channels == self._accepted:
            return
        self._connected = connected
        self._accepted = channels
        try:
            self._on_state(connected, channels)
        except Exception:
            _LOGGER.exception("Unhandled error while reporting the Silo events socket state")

    def _report_access_changed(self) -> None:
        if self._on_access_changed is None:
            return
        try:
            self._on_access_changed()
        except Exception:
            _LOGGER.exception("Unhandled error while reporting changed Silo access")

    def _stop(self, reason: RealtimeStop) -> None:
        self.stopped = reason
        _LOGGER.debug("Silo live updates stopped: %s", reason.value)
        if self._on_stopped is not None:
            self._on_stopped(reason)
