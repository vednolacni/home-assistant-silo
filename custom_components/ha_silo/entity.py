"""Shared entity plumbing for ha-silo."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator
from homeassistant.util import slugify

from .const import DEFAULT_NAME, DOMAIN, MANUFACTURER
from .coordinator import HaSiloConfigEntry, HaSiloRuntime

#: Ending of the name of a playback device, which sets it apart from the same
#: device in another integration.
DEVICE_SUFFIX = " (Silo)"

#: Home Assistant links a device to its parent by ``via_device_id`` and has
#: deprecated ``via_device``. The oldest supported release knows only the latter.
_LINKS_BY_ID = "via_device_id" in (dr.DeviceRegistry.async_get_or_create.__kwdefaults__ or {})


def server_identifier(entry: HaSiloConfigEntry) -> str:
    """Stable identifier of the server behind a config entry."""
    return entry.unique_id or entry.entry_id


def server_unique_id(entry: HaSiloConfigEntry, key: str) -> str:
    """Unique id of an entity of the server's own device."""
    return f"{server_identifier(entry)}_{key}"


def object_prefix(entry: HaSiloConfigEntry) -> str:
    """Prefix of suggested entity ids.

    The default server gets ``ha_silo``; a server with its own name gets
    ``ha_silo_<name>``, which keeps two servers apart.
    """
    slug = slugify(entry.title)
    if not slug or slug == slugify(DEFAULT_NAME):
        return DOMAIN
    return f"{DOMAIN}_{slug}"


def _server_device_fields(entry: HaSiloConfigEntry) -> dict[str, Any]:
    hub = entry.runtime_data.hub
    return {
        "identifiers": {(DOMAIN, server_identifier(entry))},
        "name": entry.title,
        "manufacturer": MANUFACTURER,
        "model": "Media server",
        "sw_version": hub.server_version,
        "configuration_url": hub.url,
        "entry_type": DeviceEntryType.SERVICE,
    }


def server_device_info(entry: HaSiloConfigEntry) -> DeviceInfo:
    """Describe the server's device to the entities on it."""
    return DeviceInfo(**_server_device_fields(entry))


@callback
def async_ensure_server_device(hass: HomeAssistant, entry: HaSiloConfigEntry) -> dr.DeviceEntry:
    """Create the server's device registry entry, or bring it up to date."""
    # The fields are passed one by one: newer releases report a ``DeviceInfo``
    # that is unpacked like a mapping.
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **_server_device_fields(entry)
    )


@callback
def playback_device_info(
    hass: HomeAssistant,
    entry: HaSiloConfigEntry,
    device_id: str,
    name: str,
    model: str | None,
) -> DeviceInfo:
    """Describe a playback device, which hangs below the server's device."""
    server = server_identifier(entry)
    link: dict[str, Any] = (
        {"via_device_id": async_ensure_server_device(hass, entry).id}
        if _LINKS_BY_ID
        else {"via_device": (DOMAIN, server)}
    )
    return DeviceInfo(
        identifiers={(DOMAIN, f"{server}_device_{device_id}")},
        name=f"{name}{DEVICE_SUFFIX}",
        model=model,
        **link,
    )


class HaSiloEntity[CoordinatorT: DataUpdateCoordinator[Any]](CoordinatorEntity[CoordinatorT]):
    """An entity of the server device, named by its translation key."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: CoordinatorT,
        entry: HaSiloConfigEntry,
        key: str,
        platform: str,
    ) -> None:
        """Bind the entity to its coordinator and the server device."""
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = server_unique_id(entry, key)
        self._attr_translation_key = key
        self._attr_device_info = server_device_info(entry)
        self.entity_id = f"{platform}.{object_prefix(entry)}_{key}"

    @property
    def runtime(self) -> HaSiloRuntime:
        """Runtime data of the config entry."""
        return self._entry.runtime_data
