"""Media players: one per Silo profile and one per playback device.

A profile player answers "what is this person watching", a device player
"what is playing on this screen". Both follow the same live sessions.
"""

from __future__ import annotations

from datetime import datetime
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
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, ServiceResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util, slugify

from .api import COMMAND_ACTIONS, MAX_DEADLINE_MS, SiloError
from .const import DOMAIN
from .coordinator import SilohaConfigEntry, SilohaRuntime, SiloSessionsCoordinator
from .entity import object_prefix, server_device_info
from .hub import Capability
from .messaging import (
    async_send_message,
    async_send_to_target,
    command_error,
    messages_available,
    no_session_error,
)
from .models import SiloProfile, SiloSession, select_session
from .players import PlayerRoster, device_unique_id, profile_unique_id

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

#: Seconds the reported position may differ from the expected one before the
#: state is rewritten. Below it the frontend's own clock is still right.
POSITION_TOLERANCE = 3.0
#: Failed poster downloads that give the picture a new address.
MAX_POSTER_RETRIES = 5
#: Seconds until the picture has its new address, times the failures so far. The
#: frontend asks for a new address at once, and a server that just restarts
#: would use up the retries in a moment.
POSTER_RETRY_DELAY = 5.0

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
#: Commands only the player itself can carry out. The server ends a session
#: without the player's help, so stop needs no live connection.
_LANE_ACTIONS = frozenset({"pause", "resume"})


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SilohaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the players and keep creating them as profiles and devices appear."""
    runtime = entry.runtime_data
    if not runtime.sessions.enabled:
        return
    PlayerRoster(
        hass,
        entry,
        async_add_entities,
        MEDIA_PLAYER_DOMAIN,
        lambda profile, name: SiloProfilePlayer(entry, profile, name),
        lambda device_id, name, info: SiloDevicePlayer(entry, device_id, name, info),
    ).async_start()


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
        #: Session and pause state seen last, and when that state changed.
        self._pause_seen: tuple[str, bool] | None = None
        self._pause_changed_at: datetime | None = None
        #: Item of the poster, failed downloads of it, and its picture.
        self._poster_item: str | None = None
        self._poster_failures = 0
        self._cancel_poster_retry: CALLBACK_TYPE | None = None
        self._image: tuple[bytes, str] | None = None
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
            self._pause_seen = None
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
            self._refresh_poster(None)
            self._attr_app_name = None
            self._attr_extra_state_attributes = {}
            return

        self._attr_state = (
            MediaPlayerState.PAUSED if session.is_paused else MediaPlayerState.PLAYING
        )
        features = MediaPlayerEntityFeature(0)
        hub = self._runtime.hub
        if hub.has(Capability.CONTROL):
            for action in hub.control_actions or COMMAND_ACTIONS:
                if action not in _LANE_ACTIONS or session.has_playback_control:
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
        # The link is signed and changes; the item it shows does not.
        self._refresh_poster(
            session.media_item_id or session.media_file_id or session.session_id
            if session.poster_url
            else None
        )
        attributes = {
            "session_id": session.session_id,
            "user": session.username,
            "profile": session.profile_name,
            "device": self._runtime.server.device_name(session.device_id, session.user_id),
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
            # A message needs the live connection a pause needs, and Silo tells
            # of that connection in the same field.
            "can_show_messages": session.has_playback_control and messages_available(hub),
        }
        self._attr_extra_state_attributes = {
            key: value for key, value in attributes.items() if value is not None
        }

    def _refresh_position(self, session: SiloSession) -> None:
        """Update the position only when it left the expected course."""
        now = dt_util.utcnow()
        if self._pause_seen is None or self._pause_seen[0] != session.session_id:
            self._pause_changed_at = None
        elif self._pause_seen[1] != session.is_paused:
            self._pause_changed_at = now
        self._pause_seen = (session.session_id, session.is_paused)
        if session.position is None:
            self._tracked = None
            self._attr_media_position = None
            self._attr_media_position_updated_at = None
            return
        measured_at = min(session.position_updated_at or now, now)
        if self._pause_changed_at is not None:
            # A row can be older than the pause or resume it is shown with.
            # Counting from the row would count the pause as playback.
            measured_at = max(measured_at, self._pause_changed_at)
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

    def _refresh_poster(self, item: str | None) -> None:
        """Give the picture an address that lasts as long as the item it shows.

        The frontend asks once per address, so a download that failed gets a
        new one, soon after or with the next update.
        """
        if item != self._poster_item:
            self._poster_item = item
            self._poster_failures = 0
            self._image = None
        if item is None:
            self._attr_media_image_hash = None
            return
        if self._image is not None:
            return
        stable = f"{item}#{self._poster_failures}" if self._poster_failures else item
        self._attr_media_image_hash = hashlib.sha256(stable.encode()).hexdigest()[:16]

    async def async_get_media_image(self) -> tuple[bytes | None, str | None]:
        """Fetch the poster of the playing item through the server's signed link."""
        session, item = self._session, self._poster_item
        if session is None or item is None:
            return None, None
        if self._image is not None:
            return self._image
        try:
            fetched = await self._runtime.hub.any_client.fetch_image(session.poster_url)
        except SiloError as err:
            _LOGGER.debug("Fetching the poster for %s failed: %s", self.entity_id, err)
            if item == self._poster_item and self._poster_failures < MAX_POSTER_RETRIES:
                self._poster_failures += 1
                self._schedule_poster_retry()
            return None, None
        if fetched is None:
            return None, None
        if item == self._poster_item:
            self._image = fetched
        return fetched

    @callback
    def _schedule_poster_retry(self) -> None:
        """Write the new address by itself, because the session may not change for long.

        Only a counted failure comes here, so the retries end by themselves.
        """
        self._cancel_retry()
        self._cancel_poster_retry = async_call_later(
            self.hass,
            POSTER_RETRY_DELAY * self._poster_failures,
            HassJob(self._retry_poster, f"{DOMAIN} poster retry", cancel_on_shutdown=True),
        )

    @callback
    def _retry_poster(self, _now: datetime) -> None:
        self._cancel_poster_retry = None
        self._refresh_poster(self._poster_item)
        self.async_write_ha_state()

    @callback
    def _cancel_retry(self) -> None:
        if self._cancel_poster_retry is not None:
            self._cancel_poster_retry()
            self._cancel_poster_retry = None

    async def async_will_remove_from_hass(self) -> None:
        """Leave no retry behind."""
        self._cancel_retry()
        await super().async_will_remove_from_hass()

    def _require_session(self) -> SiloSession:
        if self._session is None:
            raise no_session_error(self.entity_id)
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
            raise command_error(err) from err
        await self.coordinator.async_request_refresh()

    async def async_media_pause(self) -> None:
        """Pause playback."""
        # The server ends a session whose player does not confirm a pause or a
        # resume before the deadline, so both get the longest there is.
        await self._async_command("pause", deadline_ms=MAX_DEADLINE_MS)

    async def async_media_play(self) -> None:
        """Resume playback."""
        await self._async_command("resume", deadline_ms=MAX_DEADLINE_MS)

    async def async_media_stop(self) -> None:
        """Stop playback."""
        await self._async_command("stop")

    async def async_send_message(
        self, message: str, title: str | None = None, *, return_response: bool = False
    ) -> ServiceResponse:
        """Show a message in every live session of this player.

        A caller that wants the response is told what happened there. That
        keeps one idle player from hiding the receipts of the others.
        """
        if return_response:
            result = await async_send_message(
                self.hass, self._entry, self._sessions(), message, title
            )
            return result.as_response()
        await async_send_to_target(
            self.hass, self._entry, self.entity_id, self._sessions(), message, title
        )
        return None

    async def async_terminate_session(self, reason: str | None = None) -> None:
        """End the session and revoke its right to keep streaming."""
        await self._async_command("terminate", reason=reason)


class SiloProfilePlayer(SiloPlayer):
    """What one household profile is watching."""

    def __init__(self, entry: SilohaConfigEntry, profile: SiloProfile, name: str) -> None:
        """Create the player of one profile under the server device."""
        self._key = profile.key
        super().__init__(entry)
        self._attr_unique_id = profile_unique_id(entry, profile.key, MEDIA_PLAYER_DOMAIN)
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
        self, entry: SilohaConfigEntry, device_id: str, name: str, device_info: DeviceInfo
    ) -> None:
        """Create the player of one playback device as a device of its own."""
        self._device_id = device_id
        super().__init__(entry)
        self._attr_unique_id = device_unique_id(entry, device_id, MEDIA_PLAYER_DOMAIN)
        self._attr_device_info = device_info
        self.entity_id = f"{MEDIA_PLAYER_DOMAIN}.{object_prefix(entry)}_{slugify(name) or 'device'}"

    def _sessions(self) -> list[SiloSession]:
        return self.coordinator.sessions_for_device(self._device_id)
