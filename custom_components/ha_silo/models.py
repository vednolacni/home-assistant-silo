"""Typed views of the Silo API documents this integration reads.

The models keep only what entities use and ignore unknown fields, so a newer
server that adds fields keeps working. This module does not import Home
Assistant.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
import re
from typing import Any, Final

#: Why Silo converts or repackages a file, in its own words and in its order:
#: what is wrong with the picture comes first. ha-silo has a text for each.
ADAPTATION_REASONS: Final = (
    "video_codec_unsupported",
    "video_capability_unconfirmed",
    "dynamic_range_unsupported",
    "resolution_limit",
    "bandwidth_limit",
    "buffering",
    "bandwidth_cap",
    "server_bitrate_limit",
    "quality_selected",
    "subtitle_burn_in",
    "direct_play_failed",
    "audio_codec_unsupported",
    "audio_channels_unsupported",
    "device_workaround",
    "audio_track_selection",
    "container_unsupported",
    "subtitle_unsupported",
)
#: The form of such a word, also of one that only a newer server knows.
_WORD: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")


def parse_datetime(value: Any) -> datetime | None:
    """Parse an RFC 3339 timestamp into an aware datetime."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _text(data: Mapping[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None or value == "":
        return None
    return str(value)


def _int(data: Mapping[str, Any], key: str) -> int | None:
    value = data.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _words(data: Mapping[str, Any], key: str) -> tuple[str, ...]:
    """Read a list of words, each once. Anything else in it is left out."""
    value = data.get(key)
    if not isinstance(value, list):
        return ()
    words = (item for item in value if isinstance(item, str) and _WORD.fullmatch(item))
    return tuple(dict.fromkeys(words))


def _float(data: Mapping[str, Any], key: str) -> float | None:
    value = data.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return None


@dataclass(frozen=True, slots=True)
class SiloSession:
    """One live playback session, as ``GET /admin/sessions`` returns it."""

    session_id: str
    user_id: str
    username: str | None
    profile_id: str
    profile_name: str | None
    media_type: str | None
    media_title: str | None
    series_title: str | None
    season_number: int | None
    episode_number: int | None
    media_item_id: str | None
    media_file_id: str | None
    poster_url: str | None
    duration: float | None
    position: float | None
    position_updated_at: datetime | None
    is_paused: bool
    lifecycle_seq: int
    started_at: datetime | None
    updated_at: datetime | None
    device_id: str | None
    device_platform: str | None
    client_name: str | None
    client_label: str | None
    client_version: str | None
    client_ip: str | None
    is_jellyfin_client: bool
    has_playback_control: bool
    play_method: str | None
    adaptation_reasons: tuple[str, ...]
    video_decision: str | None
    audio_decision: str | None
    transcode_audio: bool
    stream_location: str | None
    stream_bitrate_kbps: int | None
    source_video_codec: str | None
    source_video_resolution: str | None
    source_video_height: int | None
    source_audio_codec: str | None
    source_audio_channels: int | None
    source_container: str | None
    target_video_codec: str | None
    target_resolution: str | None
    target_audio_codec: str | None
    target_audio_channels: int | None
    subtitle_language: str | None
    tone_map_mode: str | None
    transcode_hw_accel: str | None
    origin: str | None

    @classmethod
    def from_api(cls, data: Mapping[str, Any]) -> SiloSession:
        """Build a session from an API row."""
        subtitle = data.get("subtitle")
        subtitle_language = _text(subtitle, "language") if isinstance(subtitle, Mapping) else None
        updated_at = parse_datetime(data.get("updated_at"))
        return cls(
            session_id=str(data.get("session_id") or ""),
            user_id=str(data.get("user_id") or ""),
            username=_text(data, "username"),
            profile_id=str(data.get("profile_id") or ""),
            profile_name=_text(data, "profile_name"),
            media_type=_text(data, "media_type"),
            media_title=_text(data, "media_title"),
            series_title=_text(data, "series_title"),
            season_number=_int(data, "season_number"),
            episode_number=_int(data, "episode_number"),
            media_item_id=_text(data, "media_item_id"),
            media_file_id=_text(data, "media_file_id"),
            poster_url=_text(data, "poster_url"),
            duration=_float(data, "file_duration"),
            position=_float(data, "position_seconds"),
            # Older servers do not report when the position was measured.
            position_updated_at=parse_datetime(data.get("position_updated_at")) or updated_at,
            is_paused=bool(data.get("is_paused")),
            lifecycle_seq=_int(data, "lifecycle_seq") or 0,
            started_at=parse_datetime(data.get("started_at")),
            updated_at=updated_at,
            device_id=_text(data, "device_id"),
            device_platform=_text(data, "device_platform"),
            client_name=_text(data, "client_name"),
            client_label=_text(data, "client_label_full") or _text(data, "client_label"),
            client_version=_text(data, "client_version"),
            client_ip=_text(data, "client_ip"),
            is_jellyfin_client=bool(data.get("is_jellyfin_client")),
            has_playback_control=bool(data.get("has_playback_control")),
            play_method=_text(data, "effective_play_method") or _text(data, "play_method"),
            adaptation_reasons=_words(data, "adaptation_reasons"),
            video_decision=_text(data, "video_decision"),
            audio_decision=_text(data, "audio_decision"),
            transcode_audio=bool(data.get("transcode_audio")),
            stream_location=_text(data, "stream_location"),
            stream_bitrate_kbps=_int(data, "stream_bitrate_kbps"),
            source_video_codec=_text(data, "source_video_codec"),
            source_video_resolution=_text(data, "source_video_resolution"),
            source_video_height=_int(data, "source_video_height") or None,
            source_audio_codec=_text(data, "source_audio_codec"),
            source_audio_channels=_int(data, "source_audio_channels"),
            source_container=_text(data, "source_container"),
            target_video_codec=_text(data, "target_video_codec"),
            target_resolution=_text(data, "target_resolution"),
            target_audio_codec=_text(data, "target_audio_codec"),
            target_audio_channels=_int(data, "target_audio_channels") or None,
            subtitle_language=subtitle_language,
            tone_map_mode=_text(data, "tone_map_mode"),
            transcode_hw_accel=_text(data, "transcode_hw_accel"),
            origin=_text(data, "origin"),
        )

    @property
    def profile_key(self) -> tuple[str, str]:
        """Identity of the profile. Profile ids repeat across accounts."""
        return (self.user_id, self.profile_id)

    @property
    def is_transcoding(self) -> bool:
        """Whether the server converts video or audio for this session."""
        method = (self.play_method or "").lower()
        # A direct stream copies the video but converts the audio.
        return method in ("transcode", "direct_stream") or self.transcode_audio

    @property
    def converts_video(self) -> bool:
        """Whether the server encodes the picture anew.

        One that is only repackaged has a target too: the codec "copy", and a
        resolution that can be another class than that of the file.
        """
        if (self.target_video_codec or "").lower() == "copy":
            return False
        return (self.video_decision or self.play_method or "").lower() == "transcode"

    @property
    def converts_audio(self) -> bool:
        """Whether the server encodes the sound anew."""
        if self.audio_decision:
            return self.audio_decision.lower() == "transcode"
        if self.transcode_audio:
            return True
        # A direct stream copies the picture and converts the sound.
        return (self.play_method or "").lower() == "direct_stream" and (
            self.target_audio_codec or ""
        ).lower() != "copy"

    @property
    def play_method_reasons(self) -> list[str]:
        """Why the file is not played as it is, as far as ha-silo knows the words."""
        return [reason for reason in self.adaptation_reasons if reason in ADAPTATION_REASONS]

    @property
    def is_remote(self) -> bool:
        """Whether the stream leaves the server's local network."""
        return self.stream_location == "remote"

    @property
    def progress_percent(self) -> float | None:
        """Playback position as a percentage of the duration."""
        if not self.duration or self.position is None:
            return None
        return round(max(0.0, min(100.0, self.position / self.duration * 100)), 1)

    @property
    def display_title(self) -> str | None:
        """Title with series and episode numbers when there are any."""
        if not self.series_title:
            return self.media_title
        numbers = ""
        if self.season_number is not None and self.episode_number is not None:
            numbers = f" S{self.season_number:02d}E{self.episode_number:02d}"
        if self.media_title and self.media_title != self.series_title:
            return f"{self.series_title}{numbers} - {self.media_title}"
        return f"{self.series_title}{numbers}"

    def activity_rank(self) -> tuple[int, float]:
        """Sort key that prefers playing sessions, then the latest update."""
        updated = self.updated_at.timestamp() if self.updated_at else 0.0
        return (0 if self.is_paused else 1, updated)


@dataclass(frozen=True, slots=True)
class SiloProfile:
    """A household profile of a login account."""

    user_id: str
    username: str | None
    profile_id: str
    name: str
    is_primary: bool = False
    is_child: bool = False
    avatar_url: str | None = None
    #: False when the login account it belongs to is disabled.
    enabled: bool = True

    @property
    def key(self) -> tuple[str, str]:
        """Identity of the profile. Profile ids repeat across accounts."""
        return (self.user_id, self.profile_id)

    @classmethod
    def from_api(
        cls,
        data: Mapping[str, Any],
        *,
        user_id: str,
        username: str | None,
        enabled: bool = True,
    ) -> SiloProfile:
        """Build a profile from an administrator or account profile row."""
        profile_id = str(data.get("id") or data.get("profile_id") or "")
        return cls(
            user_id=user_id,
            username=username,
            profile_id=profile_id,
            name=_text(data, "name") or _text(data, "profile_name") or username or profile_id,
            is_primary=bool(data.get("is_primary")),
            is_child=bool(data.get("is_child")),
            avatar_url=_text(data, "avatar_url"),
            enabled=enabled,
        )


@dataclass(frozen=True, slots=True)
class SiloLibrary:
    """A media library."""

    library_id: str
    name: str
    library_type: str | None
    last_scanned_at: datetime | None = None

    @classmethod
    def from_api(cls, data: Mapping[str, Any]) -> SiloLibrary:
        """Build a library from a user or administrator library row."""
        library_id = str(data.get("id") or "")
        return cls(
            library_id=library_id,
            name=_text(data, "name") or library_id,
            library_type=_text(data, "type"),
            last_scanned_at=parse_datetime(data.get("last_scanned_at")),
        )


def select_session(sessions: list[SiloSession]) -> SiloSession | None:
    """Pick the session a player shows when it has several."""
    if not sessions:
        return None
    return max(sessions, key=SiloSession.activity_rank)
