"""Calendars: what comes out soon among the titles a profile follows.

There is one for each profile that is released for dashboards. Only an unscoped
key can read them, so without one there are none.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from homeassistant.components.calendar import (
    DOMAIN as CALENDAR_DOMAIN,
    CalendarEntity,
    CalendarEvent,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util, slugify

from .coordinator import SilomaticConfigEntry
from .entity import object_prefix, server_device_info
from .releases import Release, current, describe
from .viewing_data import (
    SiloCalendarCoordinator,
    async_drop_profile_entities,
    profile_entity_id,
)

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SilomaticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a calendar for each released profile."""
    coordinator = entry.runtime_data.calendar
    if coordinator is None:
        return
    released = coordinator.released
    shown = [profile for profile in coordinator.profiles if str(profile["id"]) in released]
    # A calendar of a profile that is no longer released must not stay behind.
    async_drop_profile_entities(
        hass,
        entry,
        CALENDAR_DOMAIN,
        {(coordinator.user_id, str(profile["id"])) for profile in shown},
    )
    names = Counter(str(profile.get("name") or "").casefold() for profile in shown)
    entities = []
    for profile in shown:
        profile_id = str(profile["id"])
        name = str(profile.get("name") or profile_id)
        if names[name.casefold()] > 1:
            name = f"{name} ({profile_id[:8]})"
        entities.append(SiloReleaseCalendar(coordinator, entry, profile_id, name))
    async_add_entities(entities)


class SiloReleaseCalendar(CoordinatorEntity[SiloCalendarCoordinator], CalendarEntity):
    """The upcoming releases one profile follows."""

    _attr_has_entity_name = True
    _attr_translation_key = "releases"

    def __init__(
        self,
        coordinator: SiloCalendarCoordinator,
        entry: SilomaticConfigEntry,
        profile_id: str,
        name: str,
    ) -> None:
        """Create the calendar under the server device, like the profile's player."""
        super().__init__(coordinator)
        self._profile_id = profile_id
        self._attr_unique_id = profile_entity_id(
            entry, (coordinator.user_id, profile_id), "releases"
        )
        self._attr_translation_placeholders = {"profile": name}
        self._attr_device_info = server_device_info(entry)
        self.entity_id = f"{CALENDAR_DOMAIN}.{object_prefix(entry)}_{slugify(name) or 'profile'}"

    @property
    def available(self) -> bool:
        """Whether this profile's calendar was read the last time."""
        return super().available and self._profile_id in (self.coordinator.data or {})

    @property
    def event(self) -> CalendarEvent | None:
        """The release that is on now, or else the next one."""
        releases = (self.coordinator.data or {}).get(self._profile_id, [])
        release = current(releases, dt_util.utcnow(), dt_util.get_default_time_zone())
        return self._entry_of(release) if release is not None else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Releases in a span of time."""
        releases = await self.coordinator.async_between(self._profile_id, start_date, end_date)
        return [self._entry_of(release) for release in releases]

    def _entry_of(self, release: Release) -> CalendarEvent:
        return CalendarEvent(
            start=release.start,
            end=release.end,
            summary=release.title,
            description=describe(release, self.coordinator.words),
            uid=release.content_id or None,
        )
