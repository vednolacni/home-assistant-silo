"""Shared entity plumbing for SiloHA."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator
from homeassistant.util import slugify

from .const import DEFAULT_NAME, DOMAIN, MANUFACTURER
from .coordinator import SilohaConfigEntry, SilohaRuntime


def server_identifier(entry: SilohaConfigEntry) -> str:
    """Stable identifier of the server behind a config entry."""
    return entry.unique_id or entry.entry_id


def object_prefix(entry: SilohaConfigEntry) -> str:
    """Prefix of suggested entity ids.

    The default server gets ``siloha``; a server with its own name gets
    ``siloha_<name>``, which keeps two servers apart.
    """
    slug = slugify(entry.title)
    if not slug or slug == slugify(DEFAULT_NAME):
        return DOMAIN
    return f"{DOMAIN}_{slug}"


def server_device_info(entry: SilohaConfigEntry) -> DeviceInfo:
    """Device registry entry of the server."""
    hub = entry.runtime_data.hub
    return DeviceInfo(
        identifiers={(DOMAIN, server_identifier(entry))},
        name=entry.title,
        manufacturer=MANUFACTURER,
        model="Media server",
        sw_version=hub.server_version,
        configuration_url=hub.url,
        entry_type=DeviceEntryType.SERVICE,
    )


class SilohaEntity[CoordinatorT: DataUpdateCoordinator[Any]](CoordinatorEntity[CoordinatorT]):
    """An entity of the server device, named by its translation key."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: CoordinatorT,
        entry: SilohaConfigEntry,
        key: str,
        platform: str,
    ) -> None:
        """Bind the entity to its coordinator and the server device."""
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{server_identifier(entry)}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = server_device_info(entry)
        self.entity_id = f"{platform}.{object_prefix(entry)}_{key}"

    @property
    def runtime(self) -> SilohaRuntime:
        """Runtime data of the config entry."""
        return self._entry.runtime_data
