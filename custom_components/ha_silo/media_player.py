"""Media players: one per Silo profile and one per playback device.

A profile player answers "what is this person watching", a device player
"what is playing on this screen". Both follow the same live sessions.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import hashlib
import logging
from typing import Any

from homeassistant.components.media_player import (
    DOMAIN as MEDIA_PLAYER_DOMAIN,
    BrowseMedia,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    HassJob,
    HomeAssistant,
    ServiceResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util, slugify

from .api import COMMAND_ACTIONS, MAX_DEADLINE_MS, SiloError
from .artwork import ANY_TOKEN, CONTENT_TYPES, PictureRef
from .const import DOMAIN
from .coordinator import HaSiloConfigEntry, HaSiloRuntime, SiloSessionsCoordinator
from .entity import object_prefix, server_device_info
from .hub import Capability
from .launch import (
    CONTAINERS,
    INTEGRATIONS,
    PLAYABLE,
    InvalidContentIdError,
    LaunchCall,
    MissingAppIdError,
    build_call,
    parse_content_id,
    read_launchers,
)
from .media_browser import async_browse, async_browse_image, async_browsing_profile
from .messaging import (
    async_send_message,
    async_send_to_target,
    command_error,
    messages_available,
    no_session_error,
)
from .models import SiloProfile, SiloSession, select_session
from .players import PlayerRoster, device_unique_id, profile_unique_id
from .playhead import Playhead
from .services import _request_error
from .shelf import BACKDROP_SIZE, DEFAULT_POSTER_SIZE, POSTER, POSTER_SIZES

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

#: Failed poster downloads that give the picture a new address.
MAX_POSTER_RETRIES = 5
#: Seconds until the picture has its new address, times the failures so far. The
#: frontend asks for a new address at once, and a server that just restarts
#: would use up the retries in a moment.
POSTER_RETRY_DELAY = 5.0
#: Seconds a TV has to show up with the title it was sent.
START_TIMEOUT = 20.0
#: Seconds between looks at the sessions meanwhile. Live updates are faster, but
#: not every key has them, and the usual interval may be longer than the wait.
START_POLL = 4.0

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
    entry: HaSiloConfigEntry,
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


def _conversion(session: SiloSession) -> dict[str, Any]:
    """Tell what the picture and the sound become, each only if it is converted."""
    target: dict[str, Any] = {}
    if session.converts_video:
        target["transcode_video_codec"] = session.target_video_codec
        target["transcode_resolution"] = session.target_resolution
    if session.converts_audio:
        target["transcode_audio_codec"] = session.target_audio_codec
        target["transcode_audio_channels"] = session.target_audio_channels
    return target


class SiloPlayer(CoordinatorEntity[SiloSessionsCoordinator], MediaPlayerEntity):
    """A view of the live session of one profile or one device."""

    _attr_has_entity_name = True
    _attr_device_class = MediaPlayerDeviceClass.TV
    _attr_translation_key = "session"
    # Good for the moment, but nothing to keep in the database.
    _unrecorded_attributes = frozenset({"session_id", "user", "play_method_reasons"})

    def __init__(self, entry: HaSiloConfigEntry) -> None:
        """Bind the player to the sessions of its server."""
        self._runtime: HaSiloRuntime = entry.runtime_data
        super().__init__(self._runtime.sessions)
        self._entry = entry
        self._session: SiloSession | None = None
        self._playhead = Playhead()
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
            self._playhead = Playhead()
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
        self._playhead.update(
            session, dt_util.utcnow(), self.coordinator.commanded.get(session.session_id)
        )
        self._attr_media_position = self._playhead.position
        self._attr_media_position_updated_at = self._playhead.measured_at
        self._attr_app_name = session.client_name or session.client_label
        # The link is signed and changes; the item it shows does not.
        self._refresh_poster(
            session.media_item_id or session.media_file_id or session.session_id
            if session.poster_url
            else None
        )
        # The stream details in the player's dialog are not asked for here. The
        # attribute custom_ui_more_info could do that, but it would empty the dialog
        # on every page that was opened before an update of ha-silo.
        attributes = {
            "session_id": session.session_id,
            "user": session.username,
            "profile": session.profile_name,
            "device": self._runtime.server.device_name(session.device_id, session.user_id),
            "device_platform": session.device_platform,
            "client": session.client_label,
            "client_version": session.client_version,
            "play_method": session.play_method,
            "play_method_reasons": session.play_method_reasons or None,
            "video_decision": session.video_decision,
            "audio_decision": session.audio_decision,
            "stream_location": session.stream_location,
            "bitrate_kbps": session.stream_bitrate_kbps,
            "video_codec": session.source_video_codec,
            "resolution": session.source_video_resolution,
            "video_height": session.source_video_height,
            "audio_codec": session.source_audio_codec,
            "audio_channels": session.source_audio_channels,
            **_conversion(session),
            "subtitle_language": session.subtitle_language,
            "session_count": len(sessions),
            # A message needs the live connection a pause needs, and Silo tells
            # of that connection in the same field.
            "can_show_messages": session.has_playback_control and messages_available(hub),
        }
        self._attr_extra_state_attributes = {
            key: value for key, value in attributes.items() if value is not None
        }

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
        """Fetch the poster of the playing item, a large one if there is any."""
        session, item = self._session, self._poster_item
        if session is None or item is None:
            return None, None
        if self._image is not None:
            return self._image
        large = await self._async_library_poster(session.media_item_id)
        if large is not None:
            if item == self._poster_item:
                self._image = large
            return large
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
        picture = (fetched[0], fetched[1].lower())
        if not picture[0] or picture[1] not in CONTENT_TYPES:
            # Home Assistant hands on what it gets under its own address, so
            # only a picture may pass. Asking again would not change the answer.
            _LOGGER.debug("The poster for %s is not a picture", self.entity_id)
            return None, None
        if item == self._poster_item:
            self._image = picture
        return picture

    async def _async_library_poster(self, content_id: str | None) -> tuple[bytes, str] | None:
        """Fetch the poster of a title from the library.

        A session links to a small one, too coarse for a card that it fills. The
        library is read as the profile that ha-silo uses, so this takes a key that
        may read it and a title that this profile can see.
        """
        pictures, profile_id = self._runtime.pictures, self._runtime.hub.profile_id
        if pictures is None or profile_id is None or content_id is None:
            return None
        ref = PictureRef(profile_id, content_id, POSTER, POSTER_SIZES[-1], ANY_TOKEN)
        try:
            picture = await pictures.fetch(ref)
        except SiloError as err:
            _LOGGER.debug("No large poster for %s: %s", self.entity_id, err)
            return None
        return picture.data, picture.content_type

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
        if action in _LANE_ACTIONS:
            self.coordinator.commanded[session.session_id] = dt_util.utcnow()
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

    def __init__(self, entry: HaSiloConfigEntry, profile: SiloProfile, name: str) -> None:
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
        self, entry: HaSiloConfigEntry, device_id: str, name: str, device_info: DeviceInfo
    ) -> None:
        """Create the player of one playback device as a device of its own."""
        self._device_id = device_id
        self._launcher = read_launchers(entry.options).get(device_id)
        #: Account and profile that played here last, to browse as.
        self._last_profile: tuple[str, str] | None = None
        #: One title is started after the other, so that nobody who taps twice
        #: sends the TV the same title twice.
        self._starting = asyncio.Lock()
        super().__init__(entry)
        self._attr_unique_id = device_unique_id(entry, device_id, MEDIA_PLAYER_DOMAIN)
        self._attr_device_info = device_info
        self.entity_id = f"{MEDIA_PLAYER_DOMAIN}.{object_prefix(entry)}_{slugify(name) or 'device'}"

    def _sessions(self) -> list[SiloSession]:
        return self.coordinator.sessions_for_device(self._device_id)

    def _refresh(self) -> None:
        super()._refresh()
        if (session := self._session) is not None:
            self._last_profile = session.profile_key
            if session.client_ip:
                self._runtime.device_addresses[self._device_id] = session.client_ip
        if self._launcher is not None:
            self._attr_supported_features |= MediaPlayerEntityFeature.PLAY_MEDIA
            if self._runtime.reader is not None:
                self._attr_supported_features |= MediaPlayerEntityFeature.BROWSE_MEDIA

    # -------------------------------------------------------- starting a title

    async def _browsing_profile(self) -> str | None:
        return await async_browsing_profile(self._entry, self._last_profile)

    async def async_browse_media(
        self,
        media_content_type: str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        """Show the library, to pick a title that this TV should play."""
        return await async_browse(
            self.hass,
            self._entry,
            await self._browsing_profile(),
            lambda content_id, image_id: self.get_browse_image_url("title", content_id, image_id),
            media_content_type,
            media_content_id,
        )

    async def async_get_browse_image(
        self,
        media_content_type: str,
        media_content_id: str,
        media_image_id: str | None = None,
    ) -> tuple[bytes | None, str | None]:
        """Fetch a picture that the media browser shows."""
        return await async_browse_image(
            self._runtime, await self._browsing_profile(), media_content_id, media_image_id
        )

    async def async_play_media(self, media_type: str, media_id: str, **kwargs: Any) -> None:
        """Start a title in Silo's app on this TV and wait until it plays."""
        # Before anything is awaited: Home Assistant forgets the context when a
        # state is written later on, and without it the call below would be made
        # with everybody's rights instead of the caller's.
        context = self._context
        try:
            content_id = parse_content_id(media_id)
        except InvalidContentIdError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="invalid_content_id"
            ) from err
        integration = self._launcher_integration()
        content_id, kind = await self._async_title_to_play(media_type, content_id)
        call = self._build_call(integration, content_id, kind)
        async with self._starting:
            await self.coordinator.async_refresh()
            rows = [row for row in self._sessions() if row.media_item_id == content_id]
            if any(not row.is_paused for row in rows):
                # Silo's app for Android TV freezes when it is sent the title
                # that it is playing. Seen on a real TV, with version 1.2.0.
                return
            before = {(row.session_id, row.media_item_id) for row in self._sessions()}
            if not await self._async_resume(rows):
                await self._async_launch(call, context)
            await self._async_confirm(content_id, before)

    def _launcher_integration(self) -> str:
        """Integration of the paired entity, if that can take a call now."""
        entity_id = self._launcher.entity_id if self._launcher else ""
        entity = er.async_get(self.hass).async_get(entity_id)
        state = self.hass.states.get(entity_id)
        if entity is None or state is None or entity.platform not in INTEGRATIONS:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="launcher_missing",
                translation_placeholders={"launcher": entity_id},
            )
        if state.state == STATE_UNAVAILABLE:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="launcher_unavailable",
                translation_placeholders={"launcher": entity_id},
            )
        return entity.platform

    async def _async_title_to_play(self, media_type: str, content_id: str) -> tuple[str, str]:
        """Id and kind of what the TV is sent.

        A series stands for the episode that the profile would watch next. The
        library also decides when the caller does not say what the title is. It
        is read as a profile that is released for dashboards, or not at all.
        """
        kind = str(media_type).casefold()
        if kind in PLAYABLE:
            return content_id, kind
        reader, profile_id = self._runtime.reader, await self._browsing_profile()
        if reader is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="catalog_unavailable",
                translation_placeholders={"server": self._entry.title},
            )
        if profile_id is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="play_not_released"
            )
        try:
            row = await reader.read_item(
                profile_id,
                content_id,
                poster_size=DEFAULT_POSTER_SIZE,
                backdrop_size=BACKDROP_SIZE,
            )
        except SiloError as err:
            raise _request_error(err, content_id=content_id) from err
        kind = str(row.get("type") or "")
        if kind in PLAYABLE:
            return content_id, kind
        if kind not in CONTAINERS:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="title_not_playable",
                translation_placeholders={"content_id": content_id},
            )
        try:
            return parse_content_id(row.get("play_content_id") or ""), "episode"
        except InvalidContentIdError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_episode_to_play",
                translation_placeholders={"content_id": content_id},
            ) from err

    def _build_call(self, integration: str, content_id: str, kind: str) -> LaunchCall:
        assert self._launcher is not None
        try:
            return build_call(integration, self._launcher, content_id, kind)
        except MissingAppIdError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="launcher_without_app",
                translation_placeholders={"launcher": self._launcher.entity_id},
            ) from err

    async def _async_resume(self, rows: list[SiloSession]) -> bool:
        """Go on with a title that is paused here. False if its app is gone.

        The server keeps a paused session for half an hour, also when the TV was
        switched off meanwhile.
        """
        if not self._runtime.hub.has(Capability.CONTROL):
            return False
        client = self._runtime.hub.client(Capability.CONTROL)
        for row in rows:
            if not row.has_playback_control:
                continue
            self.coordinator.commanded[row.session_id] = dt_util.utcnow()
            try:
                await client.session_command(row.session_id, "resume", deadline_ms=MAX_DEADLINE_MS)
            except SiloError as err:
                _LOGGER.debug("Resuming a title on %s failed: %s", self.entity_id, err)
                continue
            await self.coordinator.async_request_refresh()
            return True
        return False

    async def _async_launch(self, call: LaunchCall, context: Context | None) -> None:
        """Have the other integration open the app, with the caller's rights."""
        try:
            await self.hass.services.async_call(
                call.domain,
                call.service,
                call.data,
                blocking=True,
                context=context,
                target={"entity_id": call.entity_id},
            )
        except Unauthorized:
            raise
        except Exception as err:
            # Some of the integrations let the errors of their libraries out.
            _LOGGER.debug("Starting a title through %s failed", call.entity_id, exc_info=True)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="launch_failed",
                translation_placeholders={
                    "launcher": call.entity_id,
                    "error": str(err) or type(err).__name__,
                },
            ) from err

    async def _async_confirm(self, content_id: str, before: set[tuple[str, str | None]]) -> None:
        """Wait until the title plays here.

        None of the TVs says what became of a link, so Silo is asked. A profile
        picker or an app that is missing shows only in that nothing starts.
        """
        changed = asyncio.Event()
        remove_listener = self.coordinator.async_add_listener(changed.set)
        loop = self.hass.loop
        deadline = loop.time() + START_TIMEOUT
        try:
            while not self._has_started(content_id, before):
                left = deadline - loop.time()
                if left <= 0:
                    break
                changed.clear()
                try:
                    async with asyncio.timeout(min(left, START_POLL)):
                        await changed.wait()
                except TimeoutError:
                    await self.coordinator.async_refresh()
            else:
                return
        finally:
            remove_listener()
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="start_not_confirmed",
            translation_placeholders={"seconds": str(round(START_TIMEOUT))},
        )

    def _has_started(self, content_id: str, before: set[tuple[str, str | None]]) -> bool:
        """Whether a session tells of the title that was sent.

        If the title was here before, it was paused, and may go on in its old
        session.
        """
        return any(
            row.media_item_id in (content_id, None)
            if (row.session_id, row.media_item_id) not in before
            else row.media_item_id == content_id and not row.is_paused
            for row in self._sessions()
        )
