"""Which profiles and devices of a server have a player.

The media players and the message targets stand for the same profiles and
devices, appear and disappear together and are named alike. The rules are here
once; each platform only says what kind of entity to make.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, OPT_DEVICE_PLAYERS, OPT_PROFILE_PLAYERS
from .coordinator import SilomaticConfigEntry, SilomaticRuntime
from .entity import DEVICE_SUFFIX, playback_device_info, server_identifier
from .hub import Capability
from .models import SiloProfile

#: Ending of the unique ids per platform with an entity for each player.
UNIQUE_ID_SUFFIXES: dict[str, str] = {
    Platform.MEDIA_PLAYER: "",
    Platform.NOTIFY: "_message",
}

type MakeProfileEntity = Callable[[SiloProfile, str], Entity]
type MakeDeviceEntity = Callable[[str, str, DeviceInfo], Entity]


def _profile_prefix(entry: SilomaticConfigEntry) -> str:
    return f"{server_identifier(entry)}_profile_"


def _device_prefix(entry: SilomaticConfigEntry) -> str:
    return f"{server_identifier(entry)}_device_"


def profile_unique_id(entry: SilomaticConfigEntry, key: tuple[str, str], platform: str) -> str:
    """Unique id of a profile's entity on one platform."""
    user_id, profile_id = key
    return f"{_profile_prefix(entry)}{user_id}_{profile_id}{UNIQUE_ID_SUFFIXES[platform]}"


def device_unique_id(entry: SilomaticConfigEntry, device_id: str, platform: str) -> str:
    """Unique id of a device's entity on one platform."""
    return f"{_device_prefix(entry)}{device_id}{UNIQUE_ID_SUFFIXES[platform]}"


def _fallback_device_name(device_id: str) -> str:
    return f"Device {device_id[:8]}"


@dataclass(frozen=True, slots=True)
class KnownDevice:
    """A playback device that has a media player."""

    device_id: str
    name: str
    #: What Silo's app runs on, as the app says.
    platform: str | None


@callback
def async_known_devices(hass: HomeAssistant, entry: SilomaticConfigEntry) -> list[KnownDevice]:
    """Playback devices with a media player, by name. The entry may be unloaded."""
    prefix = _device_prefix(entry)
    registry = dr.async_get(hass)
    known = []
    for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        if entity.domain != Platform.MEDIA_PLAYER or not entity.unique_id.startswith(prefix):
            continue
        device_id = entity.unique_id[len(prefix) :]
        device = registry.async_get(entity.device_id) if entity.device_id else None
        name = ""
        if device is not None:
            name = device.name_by_user or (device.name or "").removesuffix(DEVICE_SUFFIX)
        known.append(
            KnownDevice(
                device_id,
                name or _fallback_device_name(device_id),
                device.model if device else None,
            )
        )
    return sorted(known, key=lambda device: device.name.casefold())


class PlayerRoster:
    """Keep one platform's entities in step with the profiles and devices."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SilomaticConfigEntry,
        async_add_entities: AddConfigEntryEntitiesCallback,
        platform: str,
        make_profile: MakeProfileEntity,
        make_device: MakeDeviceEntity,
    ) -> None:
        """Bind the roster to a platform and to the entities it is made of."""
        self._hass = hass
        self._entry = entry
        self._runtime: SilomaticRuntime = entry.runtime_data
        self._async_add_entities = async_add_entities
        self._platform = platform
        self._make_profile = make_profile
        self._make_device = make_device
        self._with_profiles = bool(entry.options.get(OPT_PROFILE_PLAYERS, True))
        self._with_devices = bool(entry.options.get(OPT_DEVICE_PLAYERS, True))
        self._profiles: set[tuple[str, str]] = set()
        self._devices: set[str] = set()

    @callback
    def async_start(self) -> None:
        """Add what exists now and keep adding profiles and devices as they appear."""
        self._async_tidy_registry()
        self._async_restore_devices()
        self._async_sync()
        runtime = self._runtime
        self._entry.async_on_unload(runtime.server.async_add_directory_listener(self._async_sync))
        self._entry.async_on_unload(runtime.sessions.async_add_listener(self._async_sync))
        self._entry.async_on_unload(
            self._hass.bus.async_listen(
                dr.EVENT_DEVICE_REGISTRY_UPDATED, self._async_device_registry_updated
            )
        )

    @callback
    def _async_device_registry_updated(
        self, event: Event[dr.EventDeviceRegistryUpdatedData]
    ) -> None:
        """Forget a playback device that the user removed.

        Its entities went with it. Forgotten, it gets new ones when it plays
        again, or at once with the next read while it is still playing.
        """
        if event.data["action"] != "remove":
            return
        prefix = _device_prefix(self._entry)
        for domain, identifier, *_ in event.data["device"]["identifiers"]:
            if domain == DOMAIN and identifier.startswith(prefix):
                self._devices.discard(identifier[len(prefix) :])

    def _registered(self) -> list[er.RegistryEntry]:
        return er.async_entries_for_config_entry(er.async_get(self._hass), self._entry.entry_id)

    @callback
    def _async_tidy_registry(self) -> None:
        """Remove this platform's entries that no longer stand for anything."""
        entry, server = self._entry, self._runtime.server
        # Profiles that were deleted on the server are only known to be gone
        # when the whole directory was read.
        valid_profiles: set[str] | None = None
        if self._runtime.hub.has(Capability.DIRECTORY) and server.directory_complete:
            valid_profiles = {
                profile_unique_id(entry, key, self._platform) for key in server.profiles
            }
        registry = er.async_get(self._hass)
        for entity in self._registered():
            if entity.domain != self._platform:
                continue
            unique_id = entity.unique_id
            if unique_id.startswith(_profile_prefix(entry)):
                gone = not self._with_profiles or (
                    valid_profiles is not None and unique_id not in valid_profiles
                )
            elif unique_id.startswith(_device_prefix(entry)):
                gone = not self._with_devices
            else:
                gone = False
            if gone:
                registry.async_remove(entity.entity_id)

    @callback
    def _async_restore_devices(self) -> None:
        """Bring back the devices that played before.

        A device counts when any of the platforms knows it. That gives the
        players of an older version their message target without a new play.
        """
        if not self._with_devices:
            return
        prefix = _device_prefix(self._entry)
        registry = dr.async_get(self._hass)
        restored: list[Entity] = []
        for entity in self._registered():
            suffix = UNIQUE_ID_SUFFIXES.get(entity.domain)
            if suffix is None or not entity.unique_id.startswith(prefix):
                continue
            device_id = entity.unique_id[len(prefix) :].removesuffix(suffix)
            if device_id in self._devices:
                continue
            self._devices.add(device_id)
            device = registry.async_get(entity.device_id) if entity.device_id else None
            name = self._runtime.server.device_name(device_id) or (
                (device.name or "").removesuffix(DEVICE_SUFFIX) if device else ""
            )
            restored.append(
                self._device_entity(
                    device_id,
                    name or _fallback_device_name(device_id),
                    device.model if device else None,
                )
            )
        if restored:
            self._async_add_entities(restored)

    @callback
    def _async_sync(self) -> None:
        """Add entities for profiles and devices that have none yet."""
        new = [
            *(self._new_profiles() if self._with_profiles else ()),
            *(self._new_devices() if self._with_devices else ()),
        ]
        if new:
            self._async_add_entities(new)

    def _new_profiles(self) -> list[Entity]:
        profiles = dict(self._runtime.server.profiles)
        for session in (self._runtime.sessions.data or {}).values():
            # Without directory access a profile is first known when it plays.
            if session.profile_id and session.profile_key not in profiles:
                profiles[session.profile_key] = SiloProfile(
                    user_id=session.user_id,
                    username=session.username,
                    profile_id=session.profile_id,
                    name=session.profile_name or session.username or session.profile_id,
                )
        # A disabled account cannot play. Its profiles are skipped before they
        # are remembered, so they get their entities once it is enabled again.
        active = [profile for profile in profiles.values() if profile.enabled]
        names = Counter(profile.name.casefold() for profile in active)
        new: list[Entity] = []
        for profile in active:
            if profile.key in self._profiles:
                continue
            self._profiles.add(profile.key)
            name = profile.name
            if names[name.casefold()] > 1 and profile.username:
                name = f"{name} ({profile.username})"
            new.append(self._make_profile(profile, name))
        return new

    def _new_devices(self) -> list[Entity]:
        new: list[Entity] = []
        for session in (self._runtime.sessions.data or {}).values():
            device_id = session.device_id
            if not device_id or device_id in self._devices:
                continue
            self._devices.add(device_id)
            name = (
                self._runtime.server.device_name(device_id, session.user_id)
                or session.client_label
                or session.client_name
                or _fallback_device_name(device_id)
            )
            new.append(self._device_entity(device_id, name, session.device_platform))
        return new

    def _device_entity(self, device_id: str, name: str, model: str | None) -> Entity:
        info = playback_device_info(self._hass, self._entry, device_id, name, model)
        return self._make_device(device_id, name, info)
