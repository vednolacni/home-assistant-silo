"""Notify entities: a text on the screens that are playing.

Every player has one, and one more reaches all screens of the server. They
stay available while nothing plays, because Home Assistant skips an
unavailable target without telling anyone.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.notify import (
    DOMAIN as NOTIFY_DOMAIN,
    NotifyEntity,
    NotifyEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .coordinator import HaSiloConfigEntry, SiloSessionsCoordinator
from .entity import object_prefix, server_device_info, server_identifier
from .messaging import async_send_message, async_send_to_target, messages_available
from .models import SiloProfile, SiloSession
from .players import PlayerRoster, device_unique_id, profile_unique_id

PARALLEL_UPDATES = 0

KEY_ALL_SCREENS = "all_screens"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HaSiloConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the message targets of a server that takes messages."""
    runtime = entry.runtime_data
    if not runtime.sessions.enabled or not messages_available(runtime.hub):
        return
    async_add_entities([SiloAllScreensNotify(entry)])
    PlayerRoster(
        hass,
        entry,
        async_add_entities,
        NOTIFY_DOMAIN,
        lambda profile, name: SiloProfileNotify(entry, profile, name),
        lambda device_id, name, info: SiloDeviceNotify(entry, device_id, name, info),
    ).async_start()


class SiloNotify(CoordinatorEntity[SiloSessionsCoordinator], NotifyEntity):
    """A target for messages.

    Silo shows a text and a title. From 2027.1 on, Home Assistant may hand over
    more than that. It is left out, and the message still gets there.
    """

    _attr_has_entity_name = True
    _attr_supported_features = NotifyEntityFeature.TITLE

    def __init__(self, entry: HaSiloConfigEntry) -> None:
        """Bind the target to the sessions of its server."""
        super().__init__(entry.runtime_data.sessions)
        self._entry = entry


class SiloAllScreensNotify(SiloNotify):
    """Every screen of a server that is playing and can show a message."""

    _attr_translation_key = KEY_ALL_SCREENS

    def __init__(self, entry: HaSiloConfigEntry) -> None:
        """Create the target under the server device."""
        super().__init__(entry)
        self._attr_unique_id = f"{server_identifier(entry)}_{KEY_ALL_SCREENS}_message"
        self._attr_device_info = server_device_info(entry)
        self.entity_id = f"{NOTIFY_DOMAIN}.{object_prefix(entry)}_{KEY_ALL_SCREENS}"

    async def async_send_message(
        self, message: str, title: str | None = None, **kwargs: Any
    ) -> None:
        """Show a message on every screen.

        No screen at all is fine: an automation that announces the doorbell
        must not fail because the TV is off.
        """
        sessions = [
            session
            for session in (self.coordinator.data or {}).values()
            if session.has_playback_control
        ]
        result = await async_send_message(self.hass, self._entry, sessions, message, title)
        result.raise_if_failed()


class SiloTargetNotify(SiloNotify):
    """All live sessions of one profile or one device."""

    def _sessions(self) -> list[SiloSession]:
        """Live sessions the message goes to."""
        raise NotImplementedError

    async def async_send_message(
        self, message: str, title: str | None = None, **kwargs: Any
    ) -> None:
        """Show a message in every live session of the target."""
        # Whether a session can be controlled is the server's call here: the
        # flag in the list may lag behind the player.
        await async_send_to_target(
            self.hass, self._entry, self.entity_id, self._sessions(), message, title
        )


class SiloProfileNotify(SiloTargetNotify):
    """The screens one household profile is watching."""

    _attr_translation_key = "profile_message"

    def __init__(self, entry: HaSiloConfigEntry, profile: SiloProfile, name: str) -> None:
        """Create the target of one profile under the server device."""
        super().__init__(entry)
        self._key = profile.key
        self._attr_unique_id = profile_unique_id(entry, profile.key, NOTIFY_DOMAIN)
        self._attr_translation_placeholders = {"profile": name}
        self._attr_device_info = server_device_info(entry)
        self.entity_id = f"{NOTIFY_DOMAIN}.{object_prefix(entry)}_{slugify(name) or 'profile'}"

    def _sessions(self) -> list[SiloSession]:
        return self.coordinator.sessions_for_profile(self._key)


class SiloDeviceNotify(SiloTargetNotify):
    """The screen of one device."""

    _attr_translation_key = "device_message"

    def __init__(
        self, entry: HaSiloConfigEntry, device_id: str, name: str, device_info: DeviceInfo
    ) -> None:
        """Create the target of one device beside its player."""
        super().__init__(entry)
        self._device_id = device_id
        self._attr_unique_id = device_unique_id(entry, device_id, NOTIFY_DOMAIN)
        self._attr_device_info = device_info
        self.entity_id = f"{NOTIFY_DOMAIN}.{object_prefix(entry)}_{slugify(name) or 'device'}"

    def _sessions(self) -> list[SiloSession]:
        return self.coordinator.sessions_for_device(self._device_id)
