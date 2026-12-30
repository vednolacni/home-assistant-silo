"""Tell a library card when to read again.

A card shows what one profile sees. That changes with the catalog, with what is
marked watched or favorite, and with playback, which moves the place a title
was left at. The three are heard of in different places and may come in bursts;
the card gets one short message at a time.

Only a monitoring key hears of playback. Without one an open card is told to
look again now and then.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Final

from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_time_interval

from .const import (
    DOMAIN,
    EVENT_LIBRARY_ITEM_ADDED,
    EVENT_LIBRARY_ITEM_REMOVED,
    EVENT_LIBRARY_ITEMS_ADDED,
    EVENT_LIBRARY_ITEMS_REMOVED,
)
from .coordinator import HaSiloRuntime

CATALOG: Final = "catalog"
PROGRESS: Final = "progress"
#: Shortest time in seconds between two messages of one subscription.
QUIET_TIME: Final = 2.0
#: Seconds after which a card looks again when nobody reports playback.
LOOK_AGAIN: Final = 300.0

_CATALOG_EVENTS: Final = frozenset(
    {
        EVENT_LIBRARY_ITEM_ADDED,
        EVENT_LIBRARY_ITEM_REMOVED,
        EVENT_LIBRARY_ITEMS_ADDED,
        EVENT_LIBRARY_ITEMS_REMOVED,
    }
)


@callback
def async_watch_library(
    hass: HomeAssistant,
    runtime: HaSiloRuntime,
    profile_key: tuple[str, str],
    send: Callable[[str], None],
) -> CALLBACK_TYPE:
    """Call ``send(reason)`` when what the profile sees may have changed.

    Returns a callback that ends it. It ends by itself when the entry unloads,
    and calling it again does no harm.
    """
    watcher = _Watcher(hass, runtime, profile_key, send)
    runtime.watchers.add(watcher.stop)
    return watcher.stop


class _Watcher:
    """One subscription."""

    def __init__(
        self,
        hass: HomeAssistant,
        runtime: HaSiloRuntime,
        profile_key: tuple[str, str],
        send: Callable[[str], None],
    ) -> None:
        self._hass = hass
        self._runtime = runtime
        self._profile_key = profile_key
        self._send = send
        self._waiting: str | None = None
        self._cancel_quiet: CALLBACK_TYPE | None = None
        self._catalog = self._catalog_state()
        self._playing = self._playing_now()
        self._removers: list[CALLBACK_TYPE] = [
            runtime.events.async_listen(self._on_event),
            runtime.hub.add_state_listener(self._on_state_written),
            runtime.sessions.async_add_listener(self._on_sessions),
        ]
        if runtime.library is not None:
            self._removers.append(runtime.library.async_add_listener(self._on_library))
        if not runtime.sessions.enabled:
            self._removers.append(
                async_track_time_interval(
                    hass,
                    self._on_time,
                    timedelta(seconds=LOOK_AGAIN),
                    name=f"{DOMAIN} library subscription",
                    cancel_on_shutdown=True,
                )
            )

    # ------------------------------------------------------------------- causes

    def _catalog_state(self) -> Any:
        """What of the coordinator's data tells that the catalog changed."""
        library = self._runtime.library
        if library is None or not library.data:
            return None
        data = library.data
        return (
            dict(data.totals),
            {
                kind: [card.get("content_id") for card in cards]
                for kind, cards in data.latest.items()
            },
            [(library.library_id, library.name) for library in data.libraries],
        )

    def _playing_now(self) -> dict[str, str | None]:
        sessions = self._runtime.sessions.sessions_for_profile(self._profile_key)
        return {session.session_id: session.media_item_id for session in sessions}

    @callback
    def _on_library(self) -> None:
        before, self._catalog = self._catalog, self._catalog_state()
        if self._catalog != before:
            self._note(CATALOG)

    @callback
    def _on_event(self, event_type: str, _data: dict[str, Any]) -> None:
        if event_type in _CATALOG_EVENTS:
            self._note(CATALOG)

    @callback
    def _on_state_written(self, profile_id: str, _content_id: str) -> None:
        if profile_id == self._profile_key[1]:
            self._note(PROGRESS)

    @callback
    def _on_sessions(self) -> None:
        before, self._playing = self._playing, self._playing_now()
        # One that goes on is reported by its player; one that begins has not
        # changed anything yet.
        if any(self._playing.get(key, "") != content for key, content in before.items()):
            self._note(PROGRESS)

    @callback
    def _on_time(self, _now: datetime) -> None:
        self._note(PROGRESS)

    # ----------------------------------------------------------------- messages

    @callback
    def _note(self, reason: str) -> None:
        """Send now, or once the quiet time after the last message is over."""
        if self._cancel_quiet is None:
            self._deliver(reason)
        elif self._waiting != CATALOG:
            # A changed catalog says more: whoever hears of it reads everything.
            self._waiting = reason

    @callback
    def _deliver(self, reason: str) -> None:
        self._cancel_quiet = async_call_later(
            self._hass,
            QUIET_TIME,
            HassJob(self._quiet_is_over, f"{DOMAIN} library subscription", cancel_on_shutdown=True),
        )
        self._send(reason)

    @callback
    def _quiet_is_over(self, _now: datetime) -> None:
        self._cancel_quiet = None
        reason, self._waiting = self._waiting, None
        if reason is not None:
            self._deliver(reason)

    @callback
    def stop(self) -> None:
        """Stop listening and drop a message that waits."""
        self._runtime.watchers.discard(self.stop)
        while self._removers:
            self._removers.pop()()
        self._waiting = None
        if self._cancel_quiet is not None:
            self._cancel_quiet()
            self._cancel_quiet = None
