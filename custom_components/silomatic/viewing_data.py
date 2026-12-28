"""Coordinators for viewing: release calendars, watch time and the end credits.

What an answer means is decided in ``releases``, ``insights`` and ``markers``,
which know nothing of Home Assistant. All three parts are optional: they exist
when a configured key may read what they need, and a server that cannot answer
them does not keep the rest from loading.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
import logging
import time
from typing import Any, Final

from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.translation import async_get_translations
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    SiloAuthError,
    SiloConnectionError,
    SiloError,
    SiloRateLimitError,
    SiloUnavailableError,
)
from .const import (
    DOMAIN,
    EVENT_CREDITS_STARTED,
    EVENT_PLAYBACK_STOPPED,
    OPT_CALENDAR_PROFILES,
    OPT_DASHBOARD_PROFILES,
)
from .coordinator import SilomaticConfigEntry, SilomaticRuntime, session_event_data
from .entity import server_identifier
from .hub import Capability, usable_profiles
from .insights import DayViewing, read_day
from .markers import NO_MARKERS, CreditsReached, CreditsTracker, read_markers
from .models import SiloProfile
from .releases import (
    AIRING,
    MAX_DAYS,
    WORDS,
    Release,
    Window,
    between,
    near_window,
    parse_releases,
    pieces,
    window_of,
)
from .shelf import released_profiles

_LOGGER = logging.getLogger(__name__)

#: Seconds between two readings of a calendar.
CALENDAR_INTERVAL: Final = 3600
#: Seconds until a calendar that could not be read is tried again.
CALENDAR_RETRY: Final = 300
#: Seconds that days outside the kept window stay in memory.
PIECE_LIFE: Final = 300.0
#: Such pieces kept at once, over all calendars. Two different years fit.
MAX_PIECES: Final = 30

#: Seconds between two readings of the viewing statistics.
INSIGHTS_INTERVAL: Final = 900
#: The server needs a moment to write down a session that ended.
INSIGHTS_SETTLE: Final = 10.0
#: Shortest time in seconds between two readings.
INSIGHTS_COOLDOWN: Final = 60.0
#: Seconds after midnight at which the new day is read.
MIDNIGHT_DELAY: Final = 5


# -------------------------------------------------------------------- calendars


class SiloCalendarCoordinator(DataUpdateCoordinator[dict[str, list[Release]]]):
    """What comes out soon, for each profile released for dashboards.

    ``data`` holds the releases by profile id. A profile whose calendar could
    not be read is missing from it, so only its own entity is unavailable.
    """

    config_entry: SilomaticConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: SilomaticConfigEntry, runtime: SilomaticRuntime
    ) -> None:
        """Set up the coordinator for one server."""
        hub = runtime.hub
        self._client = hub.client(Capability.CALENDAR)
        access = hub.access(Capability.CALENDAR)
        #: Account the calendars belong to: the one of the key that reads them.
        self.user_id = access.account_id
        self.profiles = usable_profiles(access.profiles)
        # The profiles for the dashboard were chosen in the account that
        # browses. In another account the same id may stand for somebody else.
        self._option = (
            OPT_CALENDAR_PROFILES if hub.calendar_is_elsewhere else OPT_DASHBOARD_PROFILES
        )
        #: A later reading of ``profiles``, None before the first.
        self.latest_profiles: list[dict[str, Any]] | None = None
        #: Texts for the notes of a release, in Home Assistant's language.
        self.words: dict[str, str] = {}
        self._windows: dict[str, Window] = {}
        self._pieces: dict[tuple[str, str, Window], tuple[float, list[Release]]] = {}
        # One read at a time, whoever asks.
        self._lock = asyncio.Lock()
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} calendar",
            update_interval=timedelta(seconds=CALENDAR_INTERVAL),
            always_update=False,
        )

    @property
    def released(self) -> set[str]:
        """Ids of the profiles whose calendar may be shown."""
        return released_profiles(
            self.config_entry.options,
            self.profiles,
            self.latest_profiles,
            account=self.user_id,
            option=self._option,
        )

    async def async_read_profiles(self) -> None:
        """Read the profiles again. A PIN that was set since the start makes one private.

        A failure keeps what is known. Only a rejected key raises (``SiloAuthError``).
        """
        try:
            self.latest_profiles = await self._client.profiles()
        except SiloAuthError:
            raise
        except SiloError as err:
            _LOGGER.debug("Reading the Silo profiles failed: %s", err)

    async def _async_load_words(self) -> None:
        texts = await async_get_translations(
            self.hass, self.hass.config.language, "selector", [DOMAIN]
        )
        prefix = f"component.{DOMAIN}.selector.release_words.options."
        self.words = {word: texts[prefix + word] for word in WORDS if prefix + word in texts}

    async def _read(self, profile_id: str, window: Window) -> list[Release]:
        return parse_releases(
            await self._client.release_calendar(
                profile_id, window.first, window.last, self.hass.config.time_zone
            )
        )

    async def _async_update_data(self) -> dict[str, list[Release]]:
        await self._async_load_words()
        # Set first, so that every way out of here tries again soon.
        self.update_interval = timedelta(seconds=CALENDAR_RETRY)
        window = near_window(dt_util.now().date())
        found: dict[str, list[Release]] = {}
        error: SiloError | None = None
        async with self._lock:
            try:
                await self.async_read_profiles()
            except SiloAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            released = self.released
            for profile in self.profiles:
                profile_id = str(profile["id"])
                if profile_id not in released:
                    continue
                try:
                    found[profile_id] = await self._read(profile_id, window)
                except SiloAuthError as err:
                    raise ConfigEntryAuthFailed(str(err)) from err
                except SiloError as err:
                    _LOGGER.debug("Reading a Silo release calendar failed: %s", err)
                    error = err
        if error is not None and not found:
            raise UpdateFailed(str(error)) from error
        self._windows = dict.fromkeys(found, window)
        if error is None:
            self.update_interval = timedelta(seconds=CALENDAR_INTERVAL)
        return found

    async def async_between(self, profile_id: str, start: datetime, end: datetime) -> list[Release]:
        """Releases of a profile in a span of time, read now unless they are kept.

        Raises ``HomeAssistantError`` when they cannot be read.
        """
        if profile_id not in self.released:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="calendar_not_released"
            )
        zone = dt_util.get_default_time_zone()
        # What began shortly before the span may still be on at its start.
        window = window_of(start - AIRING, end, zone)
        kept = self._windows.get(profile_id)
        if self.last_update_success and kept is not None and kept.covers(window):
            return between(self.data[profile_id], start, end, zone)
        try:
            parts = pieces(window)
        except ValueError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="calendar_span_too_long",
                translation_placeholders={"days": str(MAX_DAYS)},
            ) from err
        found: list[Release] = []
        try:
            for part in parts:
                found += await self._async_piece(profile_id, part)
        except SiloError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="calendar_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        return between(found, start, end, zone)

    async def _async_piece(self, profile_id: str, part: Window) -> list[Release]:
        key = (profile_id, self.hass.config.time_zone, part)
        async with self._lock:
            # Looked up after waiting: the one before may have asked the same.
            now = time.monotonic()
            self._pieces = {name: piece for name, piece in self._pieces.items() if piece[0] > now}
            if key in self._pieces:
                return self._pieces[key][1]
            releases = await self._read(profile_id, part)
            while len(self._pieces) >= MAX_PIECES:
                del self._pieces[next(iter(self._pieces))]
            self._pieces[key] = (time.monotonic() + PIECE_LIFE, releases)
            return releases


# ------------------------------------------------------------------- watch time


class SiloInsightsCoordinator(DataUpdateCoordinator[DayViewing]):
    """What was watched today, by everybody and by each profile."""

    config_entry: SilomaticConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: SilomaticConfigEntry, runtime: SilomaticRuntime
    ) -> None:
        """Set up the coordinator for one server."""
        self._client = runtime.hub.client(Capability.INSIGHTS)
        self._cancel_read: CALLBACK_TYPE | None = None
        self._read_at = 0.0
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} insights",
            update_interval=timedelta(seconds=INSIGHTS_INTERVAL),
            always_update=False,
        )

    async def _async_update_data(self) -> DayViewing:
        self._read_at = time.monotonic()
        now = dt_util.now()
        today = now.date()
        # The value belongs to a day, so the new day is not kept waiting.
        midnight = dt_util.start_of_local_day(today + timedelta(days=1))
        left = int((dt_util.as_utc(midnight) - dt_util.as_utc(now)).total_seconds())
        self.update_interval = timedelta(
            seconds=min(INSIGHTS_INTERVAL, max(1, left + MIDNIGHT_DELAY))
        )
        zone = self.hass.config.time_zone
        try:
            return await read_day(
                today,
                lambda limit, offset: self._client.people_insights(
                    today, zone, limit=limit, offset=offset
                ),
            )
        except SiloAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SiloError as err:
            raise UpdateFailed(str(err)) from err

    @callback
    def async_handle_event(self, event_type: str, data: dict[str, Any]) -> None:
        """Read again soon after a session ended. Several endings make one read."""
        if event_type != EVENT_PLAYBACK_STOPPED or self._shutdown_requested or not self._listeners:
            return
        self._async_cancel()
        waited = time.monotonic() - self._read_at
        self._cancel_read = async_call_later(
            self.hass,
            max(INSIGHTS_SETTLE, INSIGHTS_COOLDOWN - waited),
            HassJob(self._read_now, f"{self.name} read", cancel_on_shutdown=True),
        )

    @callback
    def _read_now(self, _now: datetime) -> None:
        self._cancel_read = None
        self.config_entry.async_create_background_task(
            self.hass, self.async_refresh(), name=f"{DOMAIN} insights refresh"
        )

    @callback
    def _async_cancel(self) -> None:
        if self._cancel_read is not None:
            self._cancel_read()
            self._cancel_read = None

    async def async_shutdown(self) -> None:
        """Stop with the config entry, a waiting read included."""
        await super().async_shutdown()
        self._async_cancel()


class ProfileRoster:
    """Keep the sensors of the profiles in step with the server's directory.

    A profile that appears later gets its sensors without a reload, and those
    of a deleted one leave the registry, as the players of the profiles do.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SilomaticConfigEntry,
        async_add_entities: AddConfigEntryEntitiesCallback,
        platform: str,
        make: Callable[[SiloProfile, str], list[Entity]],
    ) -> None:
        """Bind the roster to a platform and to the entities it is made of."""
        self._hass = hass
        self._entry = entry
        self._server = entry.runtime_data.server
        self._complete = entry.runtime_data.hub.has(Capability.DIRECTORY)
        self._async_add_entities = async_add_entities
        self._platform = platform
        self._make = make
        self._known: set[tuple[str, str]] = set()

    @callback
    def async_start(self) -> None:
        """Add what exists now and follow the directory."""
        if self._complete and self._server.directory_complete:
            async_drop_profile_entities(
                self._hass, self._entry, self._platform, set(self._server.profiles)
            )
        self._async_sync()
        self._entry.async_on_unload(self._server.async_add_directory_listener(self._async_sync))

    @callback
    def _async_sync(self) -> None:
        # A disabled account cannot play. Its profiles are skipped before they
        # are remembered, so they get their sensors once it is enabled again.
        active = [profile for profile in self._server.profiles.values() if profile.enabled]
        names = Counter(profile.name.casefold() for profile in active)
        new: list[Entity] = []
        for profile in active:
            if profile.key in self._known:
                continue
            self._known.add(profile.key)
            name = profile.name
            if names[name.casefold()] > 1 and profile.username:
                name = f"{name} ({profile.username})"
            new += self._make(profile, name)
        if new:
            self._async_add_entities(new)


def profile_entity_id(entry: SilomaticConfigEntry, key: tuple[str, str], suffix: str) -> str:
    """Unique id of an entity that belongs to a profile."""
    user_id, profile_id = key
    return f"{server_identifier(entry)}_profile_{user_id}_{profile_id}_{suffix}"


@callback
def async_drop_profile_entities(
    hass: HomeAssistant, entry: SilomaticConfigEntry, platform: str, keep: set[tuple[str, str]]
) -> None:
    """Remove a platform's entities of the profiles that are not to be kept."""
    prefix = f"{server_identifier(entry)}_profile_"
    wanted = tuple(profile_entity_id(entry, key, "") for key in keep)
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (
            entity.domain == platform
            and entity.unique_id.startswith(prefix)
            and not entity.unique_id.startswith(wanted)
        ):
            registry.async_remove(entity.entity_id)


# ------------------------------------------------------------------ end credits


class CreditsWatcher:
    """Announce the moment a session reaches the end credits."""

    def __init__(
        self, hass: HomeAssistant, entry: SilomaticConfigEntry, runtime: SilomaticRuntime
    ) -> None:
        """Bind the watcher to the sessions of one server."""
        self._hass = hass
        self._entry = entry
        self._runtime = runtime
        self._tracker = CreditsTracker(runtime.sessions.scan_interval)
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._reading = False
        self._stopped = False

    @callback
    def async_start(self) -> None:
        """Follow the sessions until the entry unloads."""
        self._entry.async_on_unload(
            self._runtime.sessions.async_add_listener(self._async_sessions_changed)
        )
        self._entry.async_on_unload(self._async_stop)
        self._async_sessions_changed()

    @callback
    def _async_stop(self) -> None:
        self._stopped = True
        self._async_cancel()

    @callback
    def _async_cancel(self) -> None:
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None

    @callback
    def _async_sessions_changed(self) -> None:
        sessions = (self._runtime.sessions.data or {}).values()
        self._async_follow(self._tracker.update(sessions, time.monotonic(), dt_util.utcnow()))
        self._async_read_wanted()

    @callback
    def _async_read_wanted(self) -> None:
        if not self._reading and self._tracker.wanted(time.monotonic()) is not None:
            self._reading = True
            self._entry.async_create_background_task(
                self._hass, self._async_read_titles(), name=f"{DOMAIN} credits read"
            )

    async def _async_read_titles(self) -> None:
        """Read what the sessions play, one title after another."""
        hub = self._runtime.hub
        try:
            while (wanted := self._tracker.wanted(time.monotonic())) is not None:
                session_id, content_id = wanted
                markers = NO_MARKERS
                try:
                    if hub.profile_id is not None:
                        markers = read_markers(
                            await hub.client(Capability.CATALOG).catalog_item(
                                hub.profile_id, content_id
                            )
                        )
                except (SiloConnectionError, SiloRateLimitError, SiloUnavailableError) as err:
                    _LOGGER.debug("Reading the markers of a Silo title failed: %s", err)
                    self._tracker.failed(session_id, content_id, time.monotonic())
                except SiloError as err:
                    # Not asked again: a profile that may not see the title
                    # will not see it in a minute either.
                    _LOGGER.debug("Silo does not give the markers of a title: %s", err)
                    self._tracker.learn(session_id, content_id, NO_MARKERS)
                else:
                    self._tracker.learn(session_id, content_id, markers)
                self._async_follow(self._tracker.due(time.monotonic()))
        finally:
            self._reading = False

    @callback
    def _async_follow(self, reached: list[CreditsReached]) -> None:
        """Announce what was reached and set the timer for what comes next."""
        for item in reached:
            self._runtime.events.async_emit(
                EVENT_CREDITS_STARTED,
                {**session_event_data(item.session), "credits_start": item.credits_start},
            )
        self._async_cancel()
        now = time.monotonic()
        if self._tracker.outdated(now):
            self._runtime.sessions.async_request_reread()
        # Unchanged sessions are not reported, so a title that is to be read
        # again needs the timer as well.
        waits = (self._tracker.next_delay(now), self._tracker.next_read(now))
        delays = [delay for delay in waits if delay is not None]
        if delays and not self._stopped:
            self._cancel_timer = async_call_later(
                self._hass,
                min(delays),
                HassJob(self._async_timer, f"{DOMAIN} credits timer", cancel_on_shutdown=True),
            )

    @callback
    def _async_timer(self, _now: datetime) -> None:
        self._cancel_timer = None
        self._async_follow(self._tracker.due(time.monotonic()))
        self._async_read_wanted()


async def async_setup_viewing_data(hass: HomeAssistant, entry: SilomaticConfigEntry) -> None:
    """Create what this server and its API keys can feed."""
    runtime = entry.runtime_data
    hub = runtime.hub
    if hub.has(Capability.CALENDAR):
        calendar = SiloCalendarCoordinator(hass, entry, runtime)
        await calendar.async_refresh()
        runtime.calendar = calendar
    if hub.has(Capability.INSIGHTS):
        insights = SiloInsightsCoordinator(hass, entry, runtime)
        await insights.async_refresh()
        runtime.insights = insights
        entry.async_on_unload(runtime.events.async_listen(insights.async_handle_event))
    if runtime.sessions.enabled and hub.has(Capability.CATALOG):
        CreditsWatcher(hass, entry, runtime).async_start()
