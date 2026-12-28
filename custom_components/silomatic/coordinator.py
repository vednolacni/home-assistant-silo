"""Coordinators that keep Silo state for the entities.

What a change means is decided in ``tracking``, ``directory`` and ``catalog``,
which know nothing of Home Assistant. The classes here connect them to it:
timers, the config entry, the device registry and the event bus.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import partial
import logging
import time
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import SiloAuthError, SiloError
from .artwork import PictureRef, PictureStore
from .browse import LibraryReader
from .catalog import CatalogNews, SiloLibraryData, card_title, catalog_card, read_library
from .const import (
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EVENT_SILOMATIC,
    IDLE_INTERVAL,
    LIBRARY_DEBOUNCE,
    LIBRARY_INTERVAL,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    OPT_SCAN_INTERVAL,
    SERVER_INTERVAL,
)
from .directory import Directory, DirectoryReader, ServerInfoWatch
from .hub import Capability, SiloHub
from .models import SiloLibrary, SiloProfile, SiloSession
from .realtime import SiloRealtime
from .tracking import RereadGate, SessionTracker, SessionUpdate

if TYPE_CHECKING:
    from .admin_data import SiloBackupsCoordinator, SiloRequestsCoordinator
    from .viewing_data import SiloCalendarCoordinator, SiloInsightsCoordinator

__all__ = [
    "SiloLibraryCoordinator",
    "SiloLibraryData",
    "SiloServerCoordinator",
    "SiloServerData",
    "SiloSessionsCoordinator",
    "SilomaticConfigEntry",
    "SilomaticEventBus",
    "SilomaticRuntime",
    "card_title",
    "catalog_card",
    "session_event_data",
]

_LOGGER = logging.getLogger(__name__)

#: Catalog events keep arriving during a scan; re-read at least this often.
LIBRARY_MAX_WAIT = 120.0

type EventListener = Callable[[str, dict[str, Any]], None]
type SilomaticConfigEntry = ConfigEntry[SilomaticRuntime]


class SilomaticEventBus:
    """Send integration events to the Home Assistant bus and to event entities."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Bind the bus to one config entry."""
        self._hass = hass
        self._entry_id = entry_id
        self._listeners: list[EventListener] = []

    @callback
    def async_listen(self, listener: EventListener) -> CALLBACK_TYPE:
        """Call ``listener`` with every event. Returns the unsubscribe callback."""
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    @callback
    def async_emit(self, event_type: str, data: dict[str, Any]) -> None:
        """Fire one event."""
        # The data must not be able to rename the event.
        payload = {**data, "type": event_type, "config_entry_id": self._entry_id}
        self._hass.bus.async_fire(EVENT_SILOMATIC, payload)
        for listener in list(self._listeners):
            try:
                listener(event_type, data)
            except Exception:
                _LOGGER.exception("Unexpected error in a listener for Silo events")


def session_event_data(session: SiloSession) -> dict[str, Any]:
    """Describe a session in an event payload."""
    return {
        "session_id": session.session_id,
        "user_id": session.user_id,
        "username": session.username,
        "profile_id": session.profile_id,
        "profile_name": session.profile_name,
        "device_id": session.device_id,
        "device_platform": session.device_platform,
        "client_name": session.client_name,
        "media_type": session.media_type,
        "media_title": session.media_title,
        "series_title": session.series_title,
        "season_number": session.season_number,
        "episode_number": session.episode_number,
        "content_id": session.media_item_id,
        "title": session.display_title,
        "position": session.position,
        "duration": session.duration,
        "progress_percent": session.progress_percent,
        "play_method": session.play_method,
        "stream_location": session.stream_location,
    }


class SiloSessionsCoordinator(DataUpdateCoordinator[dict[str, SiloSession]]):
    """Live playback sessions.

    Lifecycle events from the socket are applied at once. Polling reconciles,
    because the socket delivers at most once, and it also refreshes positions.
    Without the socket, polling alone drives everything.
    """

    config_entry: SilomaticConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SilomaticConfigEntry,
        hub: SiloHub,
        events: SilomaticEventBus,
    ) -> None:
        """Set up the coordinator for one server."""
        self.hub = hub
        self.events = events
        self.enabled = hub.has(Capability.SESSIONS)
        self.realtime_connected = False
        #: When Home Assistant last sent a pause or a resume, by session.
        self.commanded: dict[str, datetime] = {}
        interval = int(entry.options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        self._scan_interval = max(MIN_SCAN_INTERVAL, min(interval, MAX_SCAN_INTERVAL))
        self._tracker = SessionTracker()
        self._reread = RereadGate()
        self._cancel_reread: CALLBACK_TYPE | None = None
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} sessions",
            update_interval=self._interval({}) if self.enabled else None,
            always_update=False,
        )

    @property
    def scan_interval(self) -> int:
        """Seconds between two reads of the list while something plays."""
        return self._scan_interval

    def _interval(self, sessions: dict[str, SiloSession]) -> timedelta:
        if sessions or not self.realtime_connected:
            return timedelta(seconds=self._scan_interval)
        return timedelta(seconds=IDLE_INTERVAL)

    async def _async_update_data(self) -> dict[str, SiloSession]:
        if not self.enabled:
            return {}
        self._reread.read_started()
        client = self.hub.client(Capability.SESSIONS)
        try:
            update = await self._tracker.reconcile(
                await client.sessions(), client.playback_history_entry, time.monotonic
            )
        except SiloAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SiloError as err:
            raise UpdateFailed(str(err)) from err
        self._publish(update)
        return update.sessions

    @callback
    def _publish(self, update: SessionUpdate) -> None:
        """Announce the transitions and tidy up after the sessions that ended."""
        for event in update.events:
            data = session_event_data(event.session)
            if event.end_reason is not None:
                data["end_reason"] = event.end_reason
            self.events.async_emit(event.event_type, data)
        for session_id in update.ended:
            self.commanded.pop(session_id, None)
            if self.hub.has(Capability.CONTROL):
                self.hub.client(Capability.CONTROL).forget_session(session_id)
        self.update_interval = self._interval(update.sessions)

    @callback
    def async_set_realtime(self, connected: bool) -> None:
        """Record whether the sessions channel is live."""
        if connected == self.realtime_connected:
            return
        self.realtime_connected = connected
        if not self.enabled:
            return
        self.update_interval = self._interval(self.data or {})
        # Nothing is replayed: re-read after every (re)subscription and drop.
        self.async_request_reread()

    @callback
    def async_handle_frame(self, frame: dict[str, Any]) -> None:
        """Apply one frame of the ``sessions`` channel."""
        if not self.enabled:
            return
        outcome = self._tracker.handle_frame(frame, time.monotonic())
        if outcome.reread:
            self.async_request_reread()
        if outcome.update is not None:
            self._publish(outcome.update)
            self.async_set_updated_data(outcome.update.sessions)

    @callback
    def async_request_reread(self) -> None:
        """Read the list again soon.

        ``async_request_refresh`` does not serve here: ``async_set_updated_data``
        cancels a refresh that is waiting for its cooldown.
        """
        if self._shutdown_requested:
            return
        delay = self._reread.request(time.monotonic())
        if delay is not None:
            self._cancel_reread = async_call_later(
                self.hass,
                delay,
                HassJob(self._reread_now, f"{self.name} reread", cancel_on_shutdown=True),
            )

    @callback
    def _reread_now(self, _now: datetime) -> None:
        self._cancel_reread = None
        if self._reread.timer_fired(time.monotonic()):
            self.config_entry.async_create_background_task(
                self.hass, self.async_refresh(), name=f"{DOMAIN} sessions refresh"
            )

    async def async_shutdown(self) -> None:
        """Stop with the config entry, a waiting read included."""
        await super().async_shutdown()
        if self._cancel_reread is not None:
            self._cancel_reread()
            self._cancel_reread = None

    def sessions_for_profile(self, key: tuple[str, str]) -> list[SiloSession]:
        """Live sessions of one profile."""
        return [session for session in (self.data or {}).values() if session.profile_key == key]

    def sessions_for_device(self, device_id: str) -> list[SiloSession]:
        """Live sessions on one device."""
        return [session for session in (self.data or {}).values() if session.device_id == device_id]


@dataclass(slots=True)
class SiloServerData:
    """Server documents the sensors read."""

    status: dict[str, Any] | None = None
    resources: dict[str, Any] | None = None
    requests: dict[str, Any] | None = None
    stats: dict[str, Any] | None = None
    issues: dict[str, Any] | None = None


class SiloServerCoordinator(DataUpdateCoordinator[SiloServerData]):
    """Server health, host resources, request counters and the directory."""

    config_entry: SilomaticConfigEntry

    def __init__(self, hass: HomeAssistant, entry: SilomaticConfigEntry, hub: SiloHub) -> None:
        """Set up the coordinator for one server."""
        self.hub = hub
        self._reader = DirectoryReader(hub, time.monotonic)
        self._info = ServerInfoWatch(hub)
        self._directory_listeners: list[CALLBACK_TYPE] = []
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} server",
            update_interval=timedelta(seconds=SERVER_INTERVAL),
        )

    @property
    def directory(self) -> Directory:
        """What is known about the server's people, devices and libraries."""
        return self._reader.directory

    @property
    def profiles(self) -> dict[tuple[str, str], SiloProfile]:
        """Profiles by account and profile id, those of disabled accounts included."""
        return self.directory.profiles

    @property
    def devices(self) -> dict[tuple[str, str], dict[str, Any]]:
        """Registered devices by account and device id."""
        return self.directory.devices

    @property
    def libraries(self) -> list[SiloLibrary]:
        """Enabled libraries, when a key may read the administrator's list."""
        return self.directory.libraries

    @property
    def directory_complete(self) -> bool:
        """Whether ``profiles`` lists every profile on the server."""
        return self.directory.complete

    @property
    def user_count(self) -> int | None:
        """Enabled login accounts, None when they are not known."""
        return self.directory.user_count

    async def _async_update_data(self) -> SiloServerData:
        hub = self.hub
        data = replace(self.data) if self.data else SiloServerData()
        readers = (
            (Capability.STATUS, "status", "server_status"),
            (Capability.RESOURCES, "resources", "system_resources"),
            (Capability.REQUESTS, "requests", "request_counts"),
            (Capability.STATS, "stats", "admin_stats"),
            (Capability.ISSUES, "issues", "issue_counts"),
        )
        attempted = failed = 0
        last_error: SiloError | None = None
        for capability, attribute, method in readers:
            if not hub.has(capability):
                continue
            attempted += 1
            try:
                setattr(data, attribute, await getattr(hub.client(capability), method)())
            except SiloAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except SiloError as err:
                failed += 1
                last_error = err
                _LOGGER.debug("Reading Silo %s failed: %s", attribute, err)
        if attempted and failed == attempted:
            raise UpdateFailed(str(last_error))

        directory_read = self._reader.due
        try:
            if directory_read:
                await self.async_refresh_directory()
        except SiloAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        if await self._info.check(data.status, directory_read=directory_read):
            self._update_device_version()
        return data

    @callback
    def _update_device_version(self) -> None:
        """Show a new server version on the server's device."""
        identifier = (DOMAIN, self.config_entry.unique_id or self.config_entry.entry_id)
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(registry, self.config_entry.entry_id):
            if identifier in device.identifiers:
                registry.async_update_device(device.id, sw_version=self.hub.server_version)

    async def async_refresh_directory(self) -> None:
        """Re-read the profiles, devices and libraries that entities are made for.

        A part that cannot be read keeps its last state. Only a rejected key
        raises (``SiloAuthError``).
        """
        if await self._reader.refresh():
            for listener in list(self._directory_listeners):
                listener()

    @callback
    def async_add_directory_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call ``listener`` when profiles, devices or libraries change."""
        self._directory_listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._directory_listeners:
                self._directory_listeners.remove(listener)

        return remove

    def device_name(self, device_id: str | None, user_id: str | None = None) -> str | None:
        """Name a device registered under, as the given account calls it."""
        return self.directory.device_name(device_id, user_id)


class SiloLibraryCoordinator(DataUpdateCoordinator[SiloLibraryData]):
    """Catalog totals and newest items, as the acting profile sees them."""

    config_entry: SilomaticConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SilomaticConfigEntry,
        hub: SiloHub,
        events: SilomaticEventBus,
    ) -> None:
        """Set up the coordinator for one server."""
        self.hub = hub
        self.events = events
        self.last_change: datetime | None = None
        self._news = CatalogNews(events.async_emit)
        # Monotonic time of the first frame the next flush will answer.
        self._pending_since: float | None = None
        # Whether the next flush has to read the lists again first.
        self._stale = False
        self._flushing = False
        self._was_live: bool | None = None
        self._cancel_flush: CALLBACK_TYPE | None = None
        self._flush_at = 0.0
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} library",
            update_interval=timedelta(seconds=LIBRARY_INTERVAL),
        )

    async def _async_update_data(self) -> SiloLibraryData:
        profile_id = self.hub.profile_id
        if profile_id is None:
            raise UpdateFailed("No profile is available for catalog requests")
        try:
            reading = await read_library(self.hub.client(Capability.CATALOG), profile_id)
        except SiloAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SiloError as err:
            raise UpdateFailed(str(err)) from err
        now, utcnow = time.monotonic(), dt_util.utcnow()
        for kind, cards in reading.newest.items():
            self._news.note_newest(kind, cards, now, utcnow)
        self._schedule_waiting()
        return reading.data

    @callback
    def async_set_realtime(self, connected: bool) -> None:
        """Record whether the catalog channel is live."""
        if connected and self._was_live is False:
            # Nothing is replayed, so changes made while the socket was down
            # are found by reading again.
            self._stale = True
            self._schedule_flush(0.0)
        self._was_live = connected

    @callback
    def async_handle_frame(self, frame: dict[str, Any]) -> None:
        """Note one frame of the ``catalog`` channel and schedule a re-read."""
        if frame.get("type") != "event":
            return
        now = time.monotonic()
        data = frame.get("data")
        if frame.get("event") == "catalog.item.changed" and isinstance(data, dict):
            content_id, change = data.get("content_id"), data.get("change")
            if isinstance(content_id, str) and content_id and isinstance(change, str):
                self._news.note_change(content_id, change, now)
        self.last_change = dt_util.utcnow()
        self._stale = True
        if self._pending_since is None:
            self._pending_since = now
        waited = now - self._pending_since
        self._schedule_flush(0.0 if waited >= LIBRARY_MAX_WAIT else LIBRARY_DEBOUNCE)

    @callback
    def _schedule_flush(self, delay: float) -> None:
        """Flush after ``delay`` seconds, instead of at the time set before."""
        self.async_cancel_flush()
        if self._shutdown_requested:
            return
        self._flush_at = time.monotonic() + delay
        self._cancel_flush = async_call_later(
            self.hass,
            delay,
            HassJob(self._flush_now, f"{self.name} flush", cancel_on_shutdown=True),
        )

    @callback
    def _schedule_waiting(self) -> None:
        """Make sure that what waits for an answer or a deadline gets its flush."""
        if self._flushing:
            return  # done again at the end of the flush
        now = time.monotonic()
        delay = self._news.next_delay(now)
        if delay is not None and (self._cancel_flush is None or now + delay < self._flush_at):
            self._schedule_flush(delay)

    @callback
    def _flush_now(self, _now: datetime) -> None:
        self._cancel_flush = None
        if self._flushing:
            # A slow server: what came in meanwhile is scheduled at the end.
            return
        self._pending_since = None
        self.config_entry.async_create_background_task(
            self.hass, self._async_flush(), name=f"{DOMAIN} library refresh"
        )

    @callback
    def async_cancel_flush(self) -> None:
        """Cancel a scheduled re-read."""
        if self._cancel_flush is not None:
            self._cancel_flush()
            self._cancel_flush = None

    async def async_shutdown(self) -> None:
        """Stop with the config entry, a scheduled re-read included."""
        await super().async_shutdown()
        self.async_cancel_flush()

    async def _async_flush(self) -> None:
        """Re-read the lists when they are stale and announce what is news."""
        self._flushing = True
        try:
            if self._stale:
                self._stale = False
                await self.async_refresh()
            hub = self.hub
            listing = (
                hub.client(Capability.EVENTS).admin_catalog_items
                if hub.has(Capability.EVENTS)
                else None
            )
            profile_id = hub.profile_id
            if await self._news.flush(
                listing=listing,
                detail=partial(self._read_item, profile_id) if profile_id is not None else None,
                clock=time.monotonic,
                utcnow=dt_util.utcnow,
            ):
                self.last_change = dt_util.utcnow()
        finally:
            self._flushing = False
            if self._stale and self._cancel_flush is None:
                self._schedule_flush(LIBRARY_DEBOUNCE)
            self._schedule_waiting()

    async def _read_item(self, profile_id: str, content_id: str) -> dict[str, Any]:
        return await self.hub.client(Capability.CATALOG).catalog_item(profile_id, content_id)


@dataclass(slots=True)
class SilomaticRuntime:
    """Everything one config entry keeps while it is loaded."""

    hub: SiloHub
    events: SilomaticEventBus
    sessions: SiloSessionsCoordinator
    server: SiloServerCoordinator
    library: SiloLibraryCoordinator | None
    realtime: SiloRealtime | None = None
    #: Reads titles for dashboards. None when no key may browse the catalog.
    reader: LibraryReader | None = field(init=False, default=None)
    pictures: PictureStore | None = field(init=False, default=None)
    #: Ends the subscriptions of library cards, one callback for each.
    watchers: set[CALLBACK_TYPE] = field(init=False, default_factory=set)
    #: Address each playback device was last seen at, to find its TV again.
    device_addresses: dict[str, str] = field(init=False, default_factory=dict)
    #: Open media requests. None when they cannot be read or are switched off.
    requests: SiloRequestsCoordinator | None = field(init=False, default=None)
    #: None when no key may read the backups.
    backups: SiloBackupsCoordinator | None = field(init=False, default=None)
    #: Upcoming releases. None when no key may read the calendar of a profile.
    calendar: SiloCalendarCoordinator | None = field(init=False, default=None)
    #: What was watched today. None when no key may read the statistics.
    insights: SiloInsightsCoordinator | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        """Prepare what library cards ask for. Nothing is read yet."""
        if self.library is None:
            return
        self.reader = LibraryReader(self.hub, time.monotonic)
        self.pictures = PictureStore(
            self.hub.client(Capability.CATALOG).fetch_image, self._read_title, time.monotonic
        )

    async def _read_title(self, ref: PictureRef) -> dict[str, Any]:
        if self.reader is None:
            return {}
        return await self.reader.read_item(
            ref.profile_id, ref.content_id, poster_size=ref.size, backdrop_size=ref.size
        )

    async def async_close(self) -> None:
        """Let go of what library cards hold, when the entry unloads."""
        for end in list(self.watchers):
            end()
        if self.pictures is not None:
            await self.pictures.close()

    @callback
    def async_handle_frame(self, frame: dict[str, Any]) -> None:
        """Route one realtime frame to the coordinator of its channel."""
        channel = frame.get("channel")
        if channel == "sessions":
            self.sessions.async_handle_frame(frame)
        elif channel == "catalog" and self.library is not None:
            self.library.async_handle_frame(frame)

    @callback
    def async_handle_realtime_state(self, connected: bool, channels: frozenset[str]) -> None:
        """Tell the coordinators which channels are live."""
        self.sessions.async_set_realtime(connected and "sessions" in channels)
        if self.library is not None:
            self.library.async_set_realtime(connected and "catalog" in channels)
        # The connectivity sensor listens to the sessions coordinator.
        self.sessions.async_update_listeners()

    @property
    def realtime_connected(self) -> bool:
        """Whether live updates are flowing."""
        return self.realtime is not None and self.realtime.connected

    @property
    def libraries(self) -> list[SiloLibrary]:
        """Libraries of the server: the administrator's list when it can be read."""
        if self.server.libraries:
            return self.server.libraries
        if self.library is not None and self.library.data:
            return self.library.data.libraries
        return []
