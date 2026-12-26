"""Media players: one per Silo profile and one per playback device.

A profile player answers "what is this person watching", a device player
"what is playing on this screen". Both follow the same live sessions.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import logging
from typing import Any

from homeassistant.components.media_player import (
    DOMAIN as MEDIA_PLAYER_DOMAIN,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util, slugify

from .api import COMMAND_ACTIONS, SiloError
from .const import DOMAIN, OPT_DEVICE_PLAYERS, OPT_PROFILE_PLAYERS
from .coordinator import SilohaConfigEntry, SilohaRuntime, SiloSessionsCoordinator
from .entity import object_prefix, server_device_info, server_identifier
from .hub import Capability
from .models import SiloProfile, SiloSession, select_session

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

#: Seconds the reported position may differ from the expected one before the
#: state is rewritten. Below it the frontend's own clock is still right.
POSITION_TOLERANCE = 3.0
DEVICE_SUFFIX = " (Silo)"

_MEDIA_TYPES: dict[str, MediaType] = {
    "movie": MediaType.MOVIE,
    "episode": MediaType.TVSHOW,
    "series": MediaType.TVSHOW,
    "podcast": MediaType.PODCAST,
}
_FEATURES: dict[str, MediaPlayerEntityFeature] = {
    "pause": MediaPlayerEntityFeature.PAUSE,
    "resume": MediaPlayerEntityFeature.PLAY,
    "stop": MediaPlayerEntityFeature.STOP,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SilohaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the players and keep creating them as profiles and devices appear."""
    runtime = entry.runtime_data
    if not runtime.sessions.enabled:
        return
    manager = _PlayerManager(hass, entry, async_add_entities)
    manager.async_prepare()
    manager.async_sync()
    entry.async_on_unload(runtime.server.async_add_directory_listener(manager.async_sync))
    entry.async_on_unload(runtime.sessions.async_add_listener(manager.async_sync))


class _PlayerManager:
    """Decide which players exist."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SilohaConfigEntry,
        async_add_entities: AddConfigEntryEntitiesCallback,
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._runtime: SilohaRuntime = entry.runtime_data
        self._async_add_entities = async_add_entities
        self._profile_players = bool(entry.options.get(OPT_PROFILE_PLAYERS, True))
        self._device_players = bool(entry.options.get(OPT_DEVICE_PLAYERS, True))
        self._profiles: set[tuple[str, str]] = set()
        self._devices: set[str] = set()
        server = server_identifier(entry)
        self._profile_prefix = f"{server}_profile_"
        self._device_prefix = f"{server}_device_"

    @callback
    def async_prepare(self) -> None:
        """Tidy the registry and bring back the device players seen before."""
        entities = er.async_get(self._hass)
        devices = dr.async_get(self._hass)
        server = self._runtime.server
        # Profiles that were deleted on the server are only known to be gone
        # when the whole directory was read.
        valid_profiles: set[str] | None = None
        if self._runtime.hub.has(Capability.DIRECTORY) and server.directory_complete:
            valid_profiles = {
                f"{self._profile_prefix}{user_id}_{profile_id}"
                for user_id, profile_id in server.profiles
            }
        restored: list[SiloPlayer] = []
        for entity in er.async_entries_for_config_entry(entities, self._entry.entry_id):
            if entity.domain != MEDIA_PLAYER_DOMAIN:
                continue
            unique_id = entity.unique_id
            if unique_id.startswith(self._profile_prefix):
                if not self._profile_players or (
                    valid_profiles is not None and unique_id not in valid_profiles
                ):
                    entities.async_remove(entity.entity_id)
            elif unique_id.startswith(self._device_prefix):
                if not self._device_players:
                    entities.async_remove(entity.entity_id)
                    continue
                device_id = unique_id[len(self._device_prefix) :]
                device = devices.async_get(entity.device_id) if entity.device_id else None
                name = server.device_name(device_id) or (
                    (device.name or "").removesuffix(DEVICE_SUFFIX) if device else ""
                )
                self._devices.add(device_id)
                restored.append(
                    SiloDevicePlayer(
                        self._entry,
                        device_id,
                        name or _fallback_device_name(device_id),
                        model=device.model if device else None,
                    )
                )
        if restored:
            self._async_add_entities(restored)

    @callback
    def async_sync(self) -> None:
        """Add players for profiles and devices that have none yet."""
        runtime = self._runtime
        sessions = list((runtime.sessions.data or {}).values())
        new: list[SiloPlayer] = []
        if self._profile_players:
            profiles = dict(runtime.server.profiles)
            for session in sessions:
                # Without directory access a profile is first known when it plays.
                if session.profile_id and session.profile_key not in profiles:
                    profiles[session.profile_key] = SiloProfile(
                        user_id=session.user_id,
                        username=session.username,
                        profile_id=session.profile_id,
                        name=session.profile_name or session.username or session.profile_id,
                    )
            names = Counter(profile.name.casefold() for profile in profiles.values())
            for key, profile in profiles.items():
                if key in self._profiles:
                    continue
                self._profiles.add(key)
                name = profile.name
                if names[name.casefold()] > 1 and profile.username:
                    name = f"{name} ({profile.username})"
                new.append(SiloProfilePlayer(self._entry, profile, name))
        if self._device_players:
            for session in sessions:
                device_id = session.device_id
                if not device_id or device_id in self._devices:
                    continue
                self._devices.add(device_id)
                name = (
                    runtime.server.device_name(device_id)
                    or session.client_label
                    or session.client_name
                    or _fallback_device_name(device_id)
                )
                new.append(
                    SiloDevicePlayer(self._entry, device_id, name, model=session.device_platform)
                )
        if new:
            self._async_add_entities(new)


def _fallback_device_name(device_id: str) -> str:
    return f"Device {device_id[:8]}"


class SiloPlayer(CoordinatorEntity[SiloSessionsCoordinator], MediaPlayerEntity):
    """A view of the live session of one profile or one device."""

    _attr_has_entity_name = True
    _attr_device_class = MediaPlayerDeviceClass.TV
    _attr_translation_key = "session"

    def __init__(self, entry: SilohaConfigEntry) -> None:
        """Bind the player to the sessions of its server."""
        self._runtime: SilohaRuntime = entry.runtime_data
        super().__init__(self._runtime.sessions)
        self._entry = entry
        self._session: SiloSession | None = None
        self._tracked: tuple[str, str | None, bool] | None = None
        self._image: tuple[str, bytes, str] | None = None
        self._attr_media_image_hash = None
        self._refresh()

    def _sessions(self) -> list[SiloSession]:
        """Live sessions this player shows."""
        raise NotImplementedError

    @property
    def session(self) -> SiloSession | None:
        """The session this player shows now."""
        return self._session

    @callback
    def _handle_coordinator_update(self) -> None:
        self._refresh()
        super()._handle_coordinator_update()

    def _refresh(self) -> None:
        """Copy the chosen session into the entity attributes."""
        sessions = self._sessions()
        session = select_session(sessions)
        self._session = session
        if session is None:
            self._tracked = None
            self._image = None
            self._attr_state = MediaPlayerState.IDLE
            self._attr_supported_features = MediaPlayerEntityFeature(0)
            self._attr_media_content_id = None
            self._attr_media_content_type = None
            self._attr_media_title = None
            self._attr_media_series_title = None
            self._attr_media_season = None
            self._attr_media_episode = None
            self._attr_media_duration = None
            self._attr_media_position = None
            self._attr_media_position_updated_at = None
            self._attr_media_image_hash = None
            self._attr_app_name = None
            self._attr_extra_state_attributes = {}
            return

        self._attr_state = (
            MediaPlayerState.PAUSED if session.is_paused else MediaPlayerState.PLAYING
        )
        features = MediaPlayerEntityFeature(0)
        hub = self._runtime.hub
        if hub.has(Capability.CONTROL) and session.has_playback_control:
            for action in hub.control_actions or COMMAND_ACTIONS:
                features |= _FEATURES.get(action, MediaPlayerEntityFeature(0))
        self._attr_supported_features = features
        self._attr_media_content_id = session.media_item_id or session.media_file_id
        media_type = (session.media_type or "").lower()
        self._attr_media_content_type = (
            _MEDIA_TYPES.get(media_type) or media_type or MediaType.VIDEO
        )
        self._attr_media_title = session.media_title or session.series_title
        self._attr_media_series_title = session.series_title
        self._attr_media_season = (
            str(session.season_number) if session.season_number is not None else None
        )
        self._attr_media_episode = (
            str(session.episode_number) if session.episode_number is not None else None
        )
        self._attr_media_duration = int(session.duration) if session.duration else None
        self._refresh_position(session)
        self._attr_app_name = session.client_name or session.client_label
        if session.poster_url:
            # The link is signed and changes; the item it shows does not.
            stable = session.media_item_id or session.media_file_id or session.session_id
            self._attr_media_image_hash = hashlib.sha256(stable.encode()).hexdigest()[:16]
        else:
            self._attr_media_image_hash = None
        attributes = {
            "session_id": session.session_id,
            "user": session.username,
            "profile": session.profile_name,
            "device": self._runtime.server.device_name(session.device_id),
            "device_platform": session.device_platform,
            "client": session.client_label,
            "client_version": session.client_version,
            "play_method": session.play_method,
            "video_decision": session.video_decision,
            "audio_decision": session.audio_decision,
            "stream_location": session.stream_location,
            "bitrate_kbps": session.stream_bitrate_kbps,
            "video_codec": session.source_video_codec,
            "resolution": session.source_video_resolution,
            "audio_codec": session.source_audio_codec,
            "audio_channels": session.source_audio_channels,
            "transcode_video_codec": session.target_video_codec,
            "transcode_resolution": session.target_resolution,
            "transcode_audio_codec": session.target_audio_codec,
            "subtitle_language": session.subtitle_language,
            "session_count": len(sessions),
        }
        self._attr_extra_state_attributes = {
            key: value for key, value in attributes.items() if value is not None
        }

    def _refresh_position(self, session: SiloSession) -> None:
        """Update the position only when it left the expected course."""
        if session.position is None:
            self._tracked = None
            self._attr_media_position = None
            self._attr_media_position_updated_at = None
            return
        measured_at = min(session.position_updated_at or dt_util.utcnow(), dt_util.utcnow())
        tracked = (session.session_id, session.media_file_id, session.is_paused)
        position = self._attr_media_position
        position_at = self._attr_media_position_updated_at
        if tracked == self._tracked and position is not None and position_at is not None:
            expected = float(position)
            if not session.is_paused:
                expected += (measured_at - position_at).total_seconds()
            if abs(session.position - expected) <= POSITION_TOLERANCE:
                return
        self._tracked = tracked
        self._attr_media_position = int(session.position)
        self._attr_media_position_updated_at = measured_at

    async def async_get_media_image(self) -> tuple[bytes | None, str | None]:
        """Fetch the poster of the playing item through the server's signed link."""
        session = self._session
        image_hash = self.media_image_hash
        if session is None or image_hash is None:
            return None, None
        if self._image is not None and self._image[0] == image_hash:
            return self._image[1], self._image[2]
        try:
            fetched = await self._runtime.hub.any_client.fetch_image(session.poster_url)
        except SiloError as err:
            _LOGGER.debug("Fetching the poster for %s failed: %s", self.entity_id, err)
            return None, None
        if fetched is None:
            return None, None
        self._image = (image_hash, *fetched)
        return fetched

    def _require_session(self) -> SiloSession:
        if self._session is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_session",
                translation_placeholders={"entity": self.entity_id},
            )
        if not self._runtime.hub.has(Capability.CONTROL):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="control_unavailable"
            )
        return self._session

    async def _async_command(self, action: str, **kwargs: Any) -> None:
        session = self._require_session()
        client = self._runtime.hub.client(Capability.CONTROL)
        try:
            if action == "terminate":
                await client.terminate_session(session.session_id, **kwargs)
            else:
                await client.session_command(session.session_id, action, **kwargs)
        except SiloError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        await self.coordinator.async_request_refresh()

    async def async_media_pause(self) -> None:
        """Pause playback."""
        await self._async_command("pause")

    async def async_media_play(self) -> None:
        """Resume playback."""
        await self._async_command("resume")

    async def async_media_stop(self) -> None:
        """Stop playback."""
        await self._async_command("stop")

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        """Show a message on the screen that is playing."""
        await self._async_command("message", message=message, title=title)

    async def async_terminate_session(self, reason: str | None = None) -> None:
        """End the session and revoke its right to keep streaming."""
        await self._async_command("terminate", reason=reason)


class SiloProfilePlayer(SiloPlayer):
    """What one household profile is watching."""

    def __init__(self, entry: SilohaConfigEntry, profile: SiloProfile, name: str) -> None:
        """Create the player of one profile under the server device."""
        self._key = profile.key
        super().__init__(entry)
        server = server_identifier(entry)
        self._attr_unique_id = f"{server}_profile_{profile.user_id}_{profile.profile_id}"
        self._attr_name = name
        self._attr_device_info = server_device_info(entry)
        self.entity_id = (
            f"{MEDIA_PLAYER_DOMAIN}.{object_prefix(entry)}_{slugify(name) or 'profile'}"
        )

    def _sessions(self) -> list[SiloSession]:
        return self.coordinator.sessions_for_profile(self._key)


class SiloDevicePlayer(SiloPlayer):
    """What is playing on one device."""

    _attr_name = None

    def __init__(
        self,
        entry: SilohaConfigEntry,
        device_id: str,
        name: str,
        *,
        model: str | None = None,
    ) -> None:
        """Create the player of one playback device as a device of its own."""
        self._device_id = device_id
        super().__init__(entry)
        server = server_identifier(entry)
        self._attr_unique_id = f"{server}_device_{device_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{server}_device_{device_id}")},
            name=f"{name}{DEVICE_SUFFIX}",
            model=model,
            via_device=(DOMAIN, server),
        )
        self.entity_id = f"{MEDIA_PLAYER_DOMAIN}.{object_prefix(entry)}_{slugify(name) or 'device'}"

    def _sessions(self) -> list[SiloSession]:
        return self.coordinator.sessions_for_device(self._device_id)
