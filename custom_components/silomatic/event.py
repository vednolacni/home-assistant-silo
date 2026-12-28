"""Event entities: what the players do and what the library gains and loses.

The integration fires these events on the Home Assistant bus as well. The
entities show the last one in the interface and make each of them a trigger
that needs no YAML.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from homeassistant.components.event import DOMAIN as EVENT_DOMAIN, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import LIBRARY_EVENTS, PLAYBACK_EVENTS, REQUEST_EVENTS
from .coordinator import SilomaticConfigEntry
from .entity import object_prefix, server_device_info, server_identifier

PARALLEL_UPDATES = 0

KEY_PLAYBACK = "playback"
KEY_LIBRARY = "library"
KEY_REQUESTS = "requests"

#: Attribute names the event platform keeps for itself.
RESERVED_ATTRIBUTES = frozenset({"event_type", "event_types"})
#: What only the event on the bus tells: the login name, and Silo's ids of
#: people, devices and sessions. Every user of Home Assistant can read a state,
#: and its history keeps it. The name of the profile says who it was.
PRIVATE_ATTRIBUTES = frozenset(
    {
        "device_id",
        "profile_id",
        "requested_by_profile_id",
        "requested_by_user_id",
        "session_id",
        "user_id",
        "username",
    }
)


def _plain(value: Any) -> Any:
    """Reduce a value to what JSON holds, without entries that are None.

    The attributes of the last event are stored to be restored after a
    restart, so they have to survive a round trip through JSON.
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {
            str(key): plain for key, item in value.items() if (plain := _plain(item)) is not None
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [plain for item in value if (plain := _plain(item)) is not None]
    return str(value)


def event_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """Turn the data of an event into state attributes."""
    left_out = RESERVED_ATTRIBUTES | PRIVATE_ATTRIBUTES
    return {
        key: plain
        for key, value in data.items()
        if key not in left_out and (plain := _plain(value)) is not None
    }


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SilomaticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the event entities this server and its API keys can feed."""
    runtime = entry.runtime_data
    entities: list[SiloEvent] = []
    if runtime.sessions.enabled:
        entities.append(SiloEvent(entry, KEY_PLAYBACK, PLAYBACK_EVENTS))
    if runtime.library is not None:
        entities.append(SiloEvent(entry, KEY_LIBRARY, LIBRARY_EVENTS))
    if runtime.requests is not None:
        entities.append(SiloEvent(entry, KEY_REQUESTS, REQUEST_EVENTS))
    async_add_entities(entities)


class SiloEvent(EventEntity):
    """The events of one kind that one server reports."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    # Long values have no place in the database.
    _unrecorded_attributes = frozenset({"overview", "content_ids"})

    def __init__(self, entry: SilomaticConfigEntry, key: str, event_types: tuple[str, ...]) -> None:
        """Create the entity under the server device."""
        self._entry = entry
        self._attr_event_types = list(event_types)
        self._attr_unique_id = f"{server_identifier(entry)}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = server_device_info(entry)
        self.entity_id = f"{EVENT_DOMAIN}.{object_prefix(entry)}_{key}"

    async def async_added_to_hass(self) -> None:
        """Start listening to the events of the server."""
        await super().async_added_to_hass()
        self.async_on_remove(self._entry.runtime_data.events.async_listen(self._async_handle_event))

    @callback
    def _async_handle_event(self, event_type: str, data: dict[str, Any]) -> None:
        """Show an event of this entity's kind."""
        if event_type not in self._attr_event_types:
            return
        self._trigger_event(event_type, event_attributes(data))
        self.async_write_ha_state()
