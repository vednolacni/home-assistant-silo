"""Coordinators that keep Silo state for the entities."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import SiloApiError, SiloAuthError, SiloError
from .const import (
    DEFAULT_SCAN_INTERVAL,
    DIRECTORY_INTERVAL,
    DOMAIN,
    EVENT_LIBRARY_ITEM_ADDED,
    EVENT_LIBRARY_ITEM_REMOVED,
    EVENT_LIBRARY_ITEMS_ADDED,
    EVENT_LIBRARY_ITEMS_REMOVED,
    EVENT_PLAYBACK_PAUSED,
    EVENT_PLAYBACK_RESUMED,
    EVENT_PLAYBACK_STARTED,
    EVENT_PLAYBACK_STOPPED,
    EVENT_SILOHA,
    IDLE_INTERVAL,
    LATEST_COUNT,
    LIBRARY_DEBOUNCE,
    LIBRARY_EVENT_LIMIT,
    LIBRARY_INTERVAL,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    MISSING_GRACE,
    OPT_SCAN_INTERVAL,
    SERVER_INTERVAL,
)
from .hub import Capability, SiloHub
from .models import SiloLibrary, SiloProfile, SiloSession, parse_datetime
from .realtime import SiloRealtime

_LOGGER = logging.getLogger(__name__)

#: Ended session ids remembered so a stale list cannot bring one back.
MAX_ENDED = 200
#: Announced catalog ids remembered so an item is reported once.
MAX_ANNOUNCED = 500
#: Catalog changes remembered between two re-reads; the rest is only counted.
MAX_PENDING = 1000
#: Catalog events keep arriving during a scan; re-read at least this often.
LIBRARY_MAX_WAIT = 120.0
MAX_DIRECTORY_USERS = 200
OVERVIEW_LIMIT = 300
LATEST_KINDS = ("movie", "series", "episode")
ANNOUNCED_KINDS = ("movie", "episode")

type EventListener = Callable[[str, dict[str, Any]], None]
type SilohaConfigEntry = ConfigEntry[SilohaRuntime]


class SilohaEventBus:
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
        payload = {"type": event_type, "config_entry_id": self._entry_id, **data}
        self._hass.bus.async_fire(EVENT_SILOHA, payload)
        for listener in list(self._listeners):
            listener(event_type, data)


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


def catalog_card(item: dict[str, Any]) -> dict[str, Any]:
    """Keep the small, stable part of a catalog item.

    Artwork links are left out on purpose: they are signed and expire.
    """
    keys = (
        "content_id",
        "title",
        "type",
        "year",
        "added_at",
        "series_id",
        "series_title",
        "season_number",
        "episode_number",
        "genres",
        "runtime",
        "content_rating",
        "rating_tmdb",
        "rating_imdb",
        "overview",
    )
    card = {key: item[key] for key in keys if item.get(key) not in (None, "", [])}
    overview = card.get("overview")
    if isinstance(overview, str) and len(overview) > OVERVIEW_LIMIT:
        card["overview"] = overview[: OVERVIEW_LIMIT - 1].rstrip() + "…"
    return card


def card_title(card: dict[str, Any]) -> str | None:
    """Title of a card, with series and episode numbers for an episode."""
    title = card.get("title")
    series = card.get("series_title")
    if not series:
        return str(title) if title else None
    season, episode = card.get("season_number"), card.get("episode_number")
    numbers = (
        f" S{season:02d}E{episode:02d}"
        if isinstance(season, int) and isinstance(episode, int)
        else ""
    )
    if title and title != series:
        return f"{series}{numbers} - {title}"
    return f"{series}{numbers}"


def _sequence(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class SiloSessionsCoordinator(DataUpdateCoordinator[dict[str, SiloSession]]):
    """Live playback sessions.

    Lifecycle events from the socket are applied at once. Polling reconciles,
    because the socket delivers at most once, and it also refreshes positions.
    Without the socket, polling alone drives everything.
    """

    config_entry: SilohaConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SilohaConfigEntry,
        hub: SiloHub,
        events: SilohaEventBus,
    ) -> None:
        """Set up the coordinator for one server."""
        self.hub = hub
        self.events = events
        self.enabled = hub.has(Capability.SESSIONS)
        self.realtime_connected = False
        interval = int(entry.options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        self._scan_interval = max(MIN_SCAN_INTERVAL, min(interval, MAX_SCAN_INTERVAL))
        # Monotonic time of the last lifecycle event received per session.
        self._event_seen: dict[str, float] = {}
        self._ended: dict[str, None] = {}
        self._announce = False
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} sessions",
            update_interval=self._interval({}) if self.enabled else None,
            always_update=False,
        )

    def _interval(self, sessions: dict[str, SiloSession]) -> timedelta:
        if sessions or not self.realtime_connected:
            return timedelta(seconds=self._scan_interval)
        return timedelta(seconds=IDLE_INTERVAL)

    async def _async_update_data(self) -> dict[str, SiloSession]:
        if not self.enabled:
            return {}
        try:
            rows = await self.hub.client(Capability.SESSIONS).sessions()
        except SiloAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SiloError as err:
            raise UpdateFailed(str(err)) from err

        now = time.monotonic()
        current = self.data or {}
        merged: dict[str, SiloSession] = {}
        for row in rows:
            session = SiloSession.from_api(row)
            if not session.session_id or session.session_id in self._ended:
                continue
            previous = current.get(session.session_id)
            if (
                previous is not None
                and previous.lifecycle_seq > session.lifecycle_seq
                and (session.lifecycle_seq or self._is_fresh(session.session_id, now))
            ):
                # An event already decided the pause state. A row that carries
                # an older sequence is stale; a row without one (older
                # servers) is trusted again once the event is no longer fresh.
                session = replace(
                    session,
                    is_paused=previous.is_paused,
                    lifecycle_seq=previous.lifecycle_seq,
                )
            merged[session.session_id] = session
        for session_id, session in current.items():
            # A list that was read before a fresh event must not drop its session.
            if session_id not in merged and self._is_fresh(session_id, now):
                merged[session_id] = session
        self._publish(current, merged)
        return merged

    def _is_fresh(self, session_id: str, now: float) -> bool:
        seen = self._event_seen.get(session_id)
        return seen is not None and now - seen < MISSING_GRACE

    def _publish(
        self,
        old: dict[str, SiloSession],
        new: dict[str, SiloSession],
        *,
        end_reasons: dict[str, str | None] | None = None,
    ) -> None:
        """Fire transition events and tidy bookkeeping for a new session map."""
        if self._announce:
            for session_id, session in new.items():
                previous = old.get(session_id)
                if previous is None:
                    self._emit(EVENT_PLAYBACK_STARTED, session)
                elif previous.media_file_id != session.media_file_id:
                    self._emit(EVENT_PLAYBACK_STOPPED, previous)
                    self._emit(EVENT_PLAYBACK_STARTED, session)
                elif previous.is_paused != session.is_paused:
                    self._emit(
                        EVENT_PLAYBACK_PAUSED if session.is_paused else EVENT_PLAYBACK_RESUMED,
                        session,
                    )
            for session_id, session in old.items():
                if session_id not in new:
                    reason = (end_reasons or {}).get(session_id)
                    self._emit(EVENT_PLAYBACK_STOPPED, session, end_reason=reason)
        self._announce = True
        for session_id in old.keys() - new.keys():
            self._event_seen.pop(session_id, None)
            if self.hub.has(Capability.CONTROL):
                self.hub.client(Capability.CONTROL).forget_session(session_id)
        if self.enabled:
            self.update_interval = self._interval(new)

    def _emit(self, event_type: str, session: SiloSession, **extra: Any) -> None:
        data = session_event_data(session)
        data.update({key: value for key, value in extra.items() if value is not None})
        self.events.async_emit(event_type, data)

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
        self._request_refresh()

    @callback
    def async_handle_frame(self, frame: dict[str, Any]) -> None:
        """Apply one frame of the ``sessions`` channel."""
        if not self.enabled:
            return
        event = frame.get("event")
        data = frame.get("data")
        if frame.get("type") != "event" or not isinstance(data, dict):
            # A snapshot and ``sessions.replaced`` carry no data: re-read.
            self._request_refresh()
            return
        session_id = str(data.get("session_id") or "")
        if not session_id:
            self._request_refresh()
            return
        sequence = _sequence(data.get("seq"))
        current = dict(self.data or {})

        if event == "session.stopped":
            self._ended[session_id] = None
            while len(self._ended) > MAX_ENDED:
                self._ended.pop(next(iter(self._ended)))
            if session_id in current:
                del current[session_id]
                reason = data.get("end_reason")
                self._apply(
                    current,
                    end_reasons={session_id: reason if isinstance(reason, str) else None},
                )
            return

        if event not in ("session.started", "session.paused", "session.resumed"):
            self._request_refresh()
            return
        if session_id in self._ended:
            return
        previous = current.get(session_id)
        row = data.get("session")
        if isinstance(row, dict):
            session = SiloSession.from_api(row)
            if session.lifecycle_seq < sequence:
                session = replace(session, lifecycle_seq=sequence)
        elif previous is not None:
            session = replace(
                previous, is_paused=data.get("state") == "paused", lifecycle_seq=sequence
            )
        else:
            self._request_refresh()
            return
        if not session.session_id:
            return
        if previous is not None and previous.lifecycle_seq > session.lifecycle_seq:
            return  # an older event that arrived late
        current[session.session_id] = session
        self._event_seen[session.session_id] = time.monotonic()
        self._apply(current)

    def _apply(
        self,
        sessions: dict[str, SiloSession],
        *,
        end_reasons: dict[str, str | None] | None = None,
    ) -> None:
        self._publish(self.data or {}, sessions, end_reasons=end_reasons)
        self.async_set_updated_data(sessions)

    def _request_refresh(self) -> None:
        self.config_entry.async_create_background_task(
            self.hass, self.async_request_refresh(), name=f"{DOMAIN} sessions refresh"
        )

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


class SiloServerCoordinator(DataUpdateCoordinator[SiloServerData]):
    """Server health, host resources, request counters and the directory."""

    config_entry: SilohaConfigEntry

    def __init__(self, hass: HomeAssistant, entry: SilohaConfigEntry, hub: SiloHub) -> None:
        """Set up the coordinator for one server."""
        self.hub = hub
        self.profiles: dict[tuple[str, str], SiloProfile] = {}
        self.devices: dict[str, dict[str, Any]] = {}
        self.libraries: list[SiloLibrary] = []
        #: Whether ``profiles`` lists every profile on the server.
        self.directory_complete = False
        self._directory_at: float | None = None
        self._directory_listeners: list[CALLBACK_TYPE] = []
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} server",
            update_interval=timedelta(seconds=SERVER_INTERVAL),
        )

    async def _async_update_data(self) -> SiloServerData:
        hub = self.hub
        data = replace(self.data) if self.data else SiloServerData()
        readers = (
            (Capability.STATUS, "status", "server_status"),
            (Capability.RESOURCES, "resources", "system_resources"),
            (Capability.REQUESTS, "requests", "request_counts"),
            (Capability.STATS, "stats", "admin_stats"),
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

        if self._directory_at is None or time.monotonic() - self._directory_at > DIRECTORY_INTERVAL:
            # Tried once per interval, also after a failure.
            self._directory_at = time.monotonic()
            try:
                await self.async_refresh_directory()
            except SiloAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except SiloError as err:
                _LOGGER.debug("Reading the Silo directory failed: %s", err)
        return data

    async def async_refresh_directory(self) -> None:
        """Re-read the profiles, devices and libraries that entities are made for."""
        hub = self.hub
        profiles: dict[tuple[str, str], SiloProfile] = {}
        devices: dict[str, dict[str, Any]] = {}
        complete = False
        if hub.has(Capability.DIRECTORY):
            client = hub.client(Capability.DIRECTORY)
            users = await client.admin_users()
            complete = len(users) <= MAX_DIRECTORY_USERS
            for user in users[:MAX_DIRECTORY_USERS]:
                user_id = str(user.get("id") or "")
                if not user_id or user.get("enabled") is False:
                    continue
                username = user.get("username")
                for row in await client.admin_user_profiles(user_id):
                    profile = SiloProfile.from_api(row, user_id=user_id, username=username)
                    if profile.profile_id:
                        profiles[profile.key] = profile
            for row in await client.admin_devices():
                if row.get("device_id"):
                    devices[str(row["device_id"])] = row
        elif hub.has(Capability.CATALOG):
            # Without administrator reads only the key owner's household is known.
            access = hub.access(Capability.CATALOG)
            user_id = str(access.account.get("id") or "")
            for row in access.profiles if user_id else []:
                profile = SiloProfile.from_api(
                    row, user_id=user_id, username=access.account.get("username")
                )
                if profile.profile_id:
                    profiles[profile.key] = profile
        libraries = self.libraries
        if hub.has(Capability.LIBRARIES):
            libraries = [
                SiloLibrary.from_api(row)
                for row in await hub.client(Capability.LIBRARIES).libraries()
                if row.get("id") and row.get("enabled") is not False
            ]
        changed = (
            profiles != self.profiles
            or devices.keys() != self.devices.keys()
            or [library.library_id for library in libraries]
            != [library.library_id for library in self.libraries]
        )
        self.profiles = profiles
        self.devices = devices
        self.libraries = libraries
        self.directory_complete = complete
        if changed:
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

    def device_name(self, device_id: str | None) -> str | None:
        """Name a device registered under, if the directory knows it."""
        if not device_id:
            return None
        name = self.devices.get(device_id, {}).get("device_name")
        return str(name) if name else None


@dataclass(slots=True)
class SiloLibraryData:
    """Catalog totals and the newest items."""

    libraries: list[SiloLibrary] = field(default_factory=list)
    totals: dict[str, int | None] = field(default_factory=dict)
    latest: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


class SiloLibraryCoordinator(DataUpdateCoordinator[SiloLibraryData]):
    """Catalog totals and newest items, as the acting profile sees them."""

    config_entry: SilohaConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SilohaConfigEntry,
        hub: SiloHub,
        events: SilohaEventBus,
    ) -> None:
        """Set up the coordinator for one server."""
        self.hub = hub
        self.events = events
        self.last_change: datetime | None = None
        self._pending_added: dict[str, None] = {}
        self._pending_removed: dict[str, None] = {}
        self._uncounted_added = 0
        self._uncounted_removed = 0
        self._pending_since: float | None = None
        self._announced: dict[str, None] = {}
        self._newest: datetime | None = None
        self._primed = False
        self._was_live: bool | None = None
        self._cancel_flush: CALLBACK_TYPE | None = None
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} library",
            update_interval=timedelta(seconds=LIBRARY_INTERVAL),
        )

    async def _async_update_data(self) -> SiloLibraryData:
        hub = self.hub
        profile_id = hub.profile_id
        if profile_id is None:
            raise UpdateFailed("No profile is available for catalog requests")
        client = hub.client(Capability.CATALOG)
        data = SiloLibraryData()
        refused: SiloApiError | None = None
        try:
            data.libraries = [
                SiloLibrary.from_api(row) for row in await client.user_libraries(profile_id)
            ]
            for kind in LATEST_KINDS:
                try:
                    document = await client.catalog(
                        profile_id, type=kind, sort="-added_at", limit=LATEST_COUNT
                    )
                except SiloAuthError:
                    raise
                except SiloApiError as err:
                    # One kind this server build does not list must not hide the others.
                    refused = err
                    _LOGGER.debug("Reading the newest Silo %s items failed: %s", kind, err)
                    continue
                total = document.get("total")
                data.totals[kind] = (
                    total if isinstance(total, int) and not isinstance(total, bool) else None
                )
                data.latest[kind] = [
                    catalog_card(item)
                    for item in document.get("items") or []
                    if isinstance(item, dict)
                ]
        except SiloAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SiloError as err:
            raise UpdateFailed(str(err)) from err
        if refused is not None and not data.latest:
            raise UpdateFailed(str(refused))
        self._announce_latest(data)
        return data

    def _mark_announced(self, content_id: str) -> None:
        self._announced[content_id] = None
        while len(self._announced) > MAX_ANNOUNCED:
            self._announced.pop(next(iter(self._announced)))

    def _announce_latest(self, data: SiloLibraryData) -> None:
        """Report items that are new in the "latest" lists.

        This is what finds new content without the events socket, and what
        catches up after the socket was down.
        """
        newest = self._newest
        for kind in ANNOUNCED_KINDS:
            for card in data.latest.get(kind, []):
                content_id = card.get("content_id")
                added_at = parse_datetime(card.get("added_at"))
                if not isinstance(content_id, str):
                    continue
                is_new = (
                    self._primed
                    and content_id not in self._announced
                    and added_at is not None
                    and (self._newest is None or added_at > self._newest)
                )
                self._mark_announced(content_id)
                if added_at is not None and (newest is None or added_at > newest):
                    newest = added_at
                if is_new:
                    self.last_change = dt_util.utcnow()
                    self.events.async_emit(EVENT_LIBRARY_ITEM_ADDED, card)
        self._newest = newest
        self._primed = True

    @callback
    def async_set_realtime(self, connected: bool) -> None:
        """Record whether the catalog channel is live."""
        if connected and self._was_live is False:
            # Nothing is replayed, so changes made while the socket was down
            # are found by reading again.
            self._schedule_flush(0.0)
        self._was_live = connected

    @callback
    def async_handle_frame(self, frame: dict[str, Any]) -> None:
        """Note one frame of the ``catalog`` channel and schedule a re-read."""
        if frame.get("type") != "event":
            return
        data = frame.get("data")
        if frame.get("event") == "catalog.item.changed" and isinstance(data, dict):
            content_id = data.get("content_id")
            change = data.get("change")
            if isinstance(content_id, str) and content_id:
                if change == "added":
                    self._pending_removed.pop(content_id, None)
                    if len(self._pending_added) < MAX_PENDING:
                        self._pending_added[content_id] = None
                    else:
                        self._uncounted_added += 1
                elif change == "removed":
                    self._pending_added.pop(content_id, None)
                    if len(self._pending_removed) < MAX_PENDING:
                        self._pending_removed[content_id] = None
                    else:
                        self._uncounted_removed += 1
        self.last_change = dt_util.utcnow()
        now = time.monotonic()
        if self._pending_since is None:
            self._pending_since = now
        waited = now - self._pending_since
        self._schedule_flush(0.0 if waited >= LIBRARY_MAX_WAIT else LIBRARY_DEBOUNCE)

    def _schedule_flush(self, delay: float) -> None:
        if self._cancel_flush is not None:
            self._cancel_flush()
        self._cancel_flush = async_call_later(self.hass, delay, self._flush_now)

    @callback
    def _flush_now(self, _now: datetime | None = None) -> None:
        self._cancel_flush = None
        self._pending_since = None
        self.config_entry.async_create_background_task(
            self.hass, self._async_flush(), name=f"{DOMAIN} library refresh"
        )

    @callback
    def async_cancel_flush(self) -> None:
        """Cancel a scheduled re-read when the entry unloads."""
        if self._cancel_flush is not None:
            self._cancel_flush()
            self._cancel_flush = None

    async def _async_flush(self) -> None:
        """Re-read the library and report what the socket announced."""
        added = [item for item in self._pending_added if item not in self._announced]
        removed = list(self._pending_removed)
        added_count = len(added) + self._uncounted_added
        removed_count = len(removed) + self._uncounted_removed
        self._pending_added.clear()
        self._pending_removed.clear()
        self._uncounted_added = self._uncounted_removed = 0
        for content_id in added:
            self._mark_announced(content_id)
        await self.async_refresh()

        if added_count > LIBRARY_EVENT_LIMIT:
            self.events.async_emit(
                EVENT_LIBRARY_ITEMS_ADDED, {"count": added_count, "content_ids": added[:50]}
            )
        else:
            profile_id = self.hub.profile_id
            client = self.hub.client(Capability.CATALOG)
            for content_id in added:
                if profile_id is None:
                    break
                try:
                    item = await client.catalog_item(profile_id, content_id)
                except SiloError as err:
                    # The acting profile may not be allowed to see the item.
                    _LOGGER.debug("Reading new Silo item %s failed: %s", content_id, err)
                    continue
                self.events.async_emit(EVENT_LIBRARY_ITEM_ADDED, catalog_card(item))
        if removed_count > LIBRARY_EVENT_LIMIT:
            self.events.async_emit(
                EVENT_LIBRARY_ITEMS_REMOVED,
                {"count": removed_count, "content_ids": removed[:50]},
            )
        else:
            for content_id in removed:
                self.events.async_emit(EVENT_LIBRARY_ITEM_REMOVED, {"content_id": content_id})


@dataclass(slots=True)
class SilohaRuntime:
    """Everything one config entry keeps while it is loaded."""

    hub: SiloHub
    events: SilohaEventBus
    sessions: SiloSessionsCoordinator
    server: SiloServerCoordinator
    library: SiloLibraryCoordinator | None
    realtime: SiloRealtime | None = None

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
