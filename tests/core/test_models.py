"""Tests of the typed views of Silo API documents."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from custom_components.ha_silo.models import (
    ADAPTATION_REASONS,
    SiloLibrary,
    SiloProfile,
    SiloSession,
    parse_datetime,
    select_session,
)

#: A row of ``GET /admin/sessions`` with every member the model reads.
FULL_ROW: dict[str, Any] = {
    "session_id": "play-8842",
    "user_id": "17",
    "username": "ines",
    "profile_id": "p-ines-2",
    "profile_name": "Ines",
    "media_type": "episode",
    "media_title": "The Long Thaw",
    "series_title": "Harbor Lights",
    "season_number": 2,
    "episode_number": 7,
    "media_item_id": "ep-55021",
    "media_file_id": "70155",
    "requested_media_file_id": "70155",
    "poster_url": "/api/v2/artwork/posters/harbor-lights.jpg?exp=1924992000&sig=5d0c",
    "file_duration": 2640,
    "position_seconds": 660.5,
    "position_updated_at": "2026-12-20T18:31:10.250Z",
    "is_paused": True,
    "lifecycle_seq": 41,
    "started_at": "2026-12-20T18:20:00Z",
    "updated_at": "2026-12-20T18:31:12Z",
    "device_id": "tv-livingroom",
    "device_platform": "tvos",
    "client_name": "Silo for TV",
    "client_label": "Silo TV",
    "client_label_full": "Silo TV 3.4 (tvOS 19)",
    "client_version": "3.4.0",
    "client_ip": "192.0.2.44",
    "is_jellyfin_client": True,
    "has_playback_control": True,
    "play_method": "direct",
    "effective_play_method": "transcode",
    "adaptation_reasons": ["resolution_limit", "audio_channels_unsupported"],
    "video_decision": "transcode",
    "audio_decision": "transcode",
    "transcode_audio": True,
    "stream_location": "remote",
    "stream_bitrate_kbps": 8200,
    "source_video_codec": "hevc",
    "source_video_resolution": "2160p",
    "source_video_height": 1606,
    "source_audio_codec": "eac3",
    "source_audio_channels": 6,
    "source_container": "mkv",
    "target_video_codec": "h264",
    "target_resolution": "1080p",
    "target_audio_codec": "aac",
    "target_audio_channels": 2,
    "subtitle": {"language": "sl", "codec": "srt", "forced": False},
    "tone_map_mode": "hable",
    "transcode_hw_accel": "vaapi",
    "origin": "native",
    "reporting_node": "main",
    "a_member_added_by_a_newer_server": {"ignored": True},
}

#: What the model makes of a row that says nothing.
EMPTY_SESSION = SiloSession(
    session_id="",
    user_id="",
    username=None,
    profile_id="",
    profile_name=None,
    media_type=None,
    media_title=None,
    series_title=None,
    season_number=None,
    episode_number=None,
    media_item_id=None,
    media_file_id=None,
    poster_url=None,
    duration=None,
    position=None,
    position_updated_at=None,
    is_paused=False,
    lifecycle_seq=0,
    started_at=None,
    updated_at=None,
    device_id=None,
    device_platform=None,
    client_name=None,
    client_label=None,
    client_version=None,
    client_ip=None,
    is_jellyfin_client=False,
    has_playback_control=False,
    play_method=None,
    adaptation_reasons=(),
    video_decision=None,
    audio_decision=None,
    transcode_audio=False,
    stream_location=None,
    stream_bitrate_kbps=None,
    source_video_codec=None,
    source_video_resolution=None,
    source_video_height=None,
    source_audio_codec=None,
    source_audio_channels=None,
    source_container=None,
    target_video_codec=None,
    target_resolution=None,
    target_audio_codec=None,
    target_audio_channels=None,
    subtitle_language=None,
    tone_map_mode=None,
    transcode_hw_accel=None,
    origin=None,
)


def session(**fields: Any) -> SiloSession:
    """Build a session from a row that holds only the given members."""
    return SiloSession.from_api(fields)


# ---------------------------------------------------------------- parse_datetime


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-12-20T18:30:00Z", datetime(2026, 12, 20, 18, 30, tzinfo=UTC)),
        ("2026-12-20T18:30:00.250Z", datetime(2026, 12, 20, 18, 30, 0, 250000, tzinfo=UTC)),
        ("2026-12-20T18:30:00+00:00", datetime(2026, 12, 20, 18, 30, tzinfo=UTC)),
        # More digits than Python keeps: the rest is cut, not refused.
        ("2026-12-20T18:30:00.123456789Z", datetime(2026, 12, 20, 18, 30, 0, 123456, tzinfo=UTC)),
    ],
)
def test_parse_datetime_reads_rfc3339_timestamps(raw: str, expected: datetime) -> None:
    """The forms a server writes all become the same aware instant."""
    parsed = parse_datetime(raw)

    assert parsed == expected
    assert parsed is not None
    assert parsed.utcoffset() == timedelta(0)


def test_parse_datetime_keeps_the_offset_of_a_local_timestamp() -> None:
    """An offset other than UTC is kept, and the instant is the same."""
    parsed = parse_datetime("2026-12-20T19:30:00+01:00")

    assert parsed == datetime(2026, 12, 20, 18, 30, tzinfo=UTC)
    assert parsed is not None
    assert parsed.utcoffset() == timedelta(hours=1)
    assert parsed.tzinfo == timezone(timedelta(hours=1))


def test_parse_datetime_takes_a_timestamp_without_zone_as_utc() -> None:
    """A naive timestamp never reaches a caller, which would compare it with aware ones."""
    assert parse_datetime("2026-12-20T18:30:00") == datetime(2026, 12, 20, 18, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    "raw",
    ["", "yesterday", "2026-13-40T00:00:00Z", "18:30", None, 1766255400, 1766255400.5, True, []],
)
def test_parse_datetime_returns_none_for_what_is_not_a_timestamp(raw: Any) -> None:
    """A missing, malformed or wrongly typed value is no timestamp, not an error."""
    assert parse_datetime(raw) is None


# ------------------------------------------------------------------ SiloSession


def test_session_from_a_full_row_reads_every_member() -> None:
    """Each member lands in its attribute, with ids as strings and times as datetimes."""
    assert SiloSession.from_api(FULL_ROW) == SiloSession(
        session_id="play-8842",
        user_id="17",
        username="ines",
        profile_id="p-ines-2",
        profile_name="Ines",
        media_type="episode",
        media_title="The Long Thaw",
        series_title="Harbor Lights",
        season_number=2,
        episode_number=7,
        media_item_id="ep-55021",
        media_file_id="70155",
        poster_url="/api/v2/artwork/posters/harbor-lights.jpg?exp=1924992000&sig=5d0c",
        duration=2640.0,
        position=660.5,
        position_updated_at=datetime(2026, 12, 20, 18, 31, 10, 250000, tzinfo=UTC),
        is_paused=True,
        lifecycle_seq=41,
        started_at=datetime(2026, 12, 20, 18, 20, tzinfo=UTC),
        updated_at=datetime(2026, 12, 20, 18, 31, 12, tzinfo=UTC),
        device_id="tv-livingroom",
        device_platform="tvos",
        client_name="Silo for TV",
        client_label="Silo TV 3.4 (tvOS 19)",
        client_version="3.4.0",
        client_ip="192.0.2.44",
        is_jellyfin_client=True,
        has_playback_control=True,
        play_method="transcode",
        adaptation_reasons=("resolution_limit", "audio_channels_unsupported"),
        video_decision="transcode",
        audio_decision="transcode",
        transcode_audio=True,
        stream_location="remote",
        stream_bitrate_kbps=8200,
        source_video_codec="hevc",
        source_video_resolution="2160p",
        source_video_height=1606,
        source_audio_codec="eac3",
        source_audio_channels=6,
        source_container="mkv",
        target_video_codec="h264",
        target_resolution="1080p",
        target_audio_codec="aac",
        target_audio_channels=2,
        subtitle_language="sl",
        tone_map_mode="hable",
        transcode_hw_accel="vaapi",
        origin="native",
    )


def test_session_from_an_empty_row_has_empty_ids_and_no_values() -> None:
    """Nothing is required: ids become empty strings and the rest None, False or 0."""
    assert SiloSession.from_api({}) == EMPTY_SESSION


def test_session_from_a_row_of_nulls_equals_the_empty_one() -> None:
    """The API writes null for what it does not know; that reads like a missing member."""
    assert SiloSession.from_api(dict.fromkeys(FULL_ROW)) == EMPTY_SESSION


def test_session_treats_empty_strings_as_missing_text() -> None:
    """An empty string is not a title, a device or a play method."""
    row = dict.fromkeys(("username", "media_title", "device_id", "play_method", "origin"), "")

    assert SiloSession.from_api(row) == EMPTY_SESSION


def test_session_turns_numeric_ids_into_strings() -> None:
    """Ids are opaque strings even when a server sends numbers."""
    built = session(session_id=8842, user_id=17, profile_id=3, media_file_id=70155)

    assert (built.session_id, built.user_id, built.profile_id) == ("8842", "17", "3")
    assert built.media_file_id == "70155"
    assert built.profile_key == ("17", "3")


def test_session_reads_numbers_that_arrive_as_text() -> None:
    """A number sent as a string is still that number."""
    built = session(
        season_number="3",
        episode_number=" 12 ",
        file_duration="5400",
        position_seconds="1350.5",
        lifecycle_seq="7",
        stream_bitrate_kbps=4500.9,
    )

    assert (built.season_number, built.episode_number) == (3, 12)
    assert (built.duration, built.position) == (5400.0, 1350.5)
    assert built.lifecycle_seq == 7
    assert built.stream_bitrate_kbps == 4500


@pytest.mark.parametrize(
    "junk",
    ["abc", "", "12.7x", [], {}, [3], {"value": 3}, True, False, float("nan")],
)
def test_session_drops_numbers_it_cannot_read(junk: Any) -> None:
    """A value of the wrong type is dropped; a boolean is never taken for a number."""
    built = session(
        season_number=junk,
        episode_number=junk,
        stream_bitrate_kbps=junk,
        source_audio_channels=junk,
        lifecycle_seq=junk,
    )

    assert built.season_number is None
    assert built.episode_number is None
    assert built.stream_bitrate_kbps is None
    assert built.source_audio_channels is None
    assert built.lifecycle_seq == 0


@pytest.mark.parametrize("junk", ["abc", "", [], {}, [3], True, False])
def test_session_drops_a_duration_or_position_it_cannot_read(junk: Any) -> None:
    """A duration or position of the wrong type is unknown, not an error."""
    built = session(file_duration=junk, position_seconds=junk)

    assert built.duration is None
    assert built.position is None
    assert built.progress_percent is None


def test_session_survives_numbers_too_large_to_convert() -> None:
    """Python's JSON reader accepts Infinity and huge integers; neither may break a row."""
    built = session(
        session_id="play-1",
        season_number=float("inf"),
        episode_number=float("-inf"),
        lifecycle_seq=float("inf"),
        file_duration=10**400,
        position_seconds=10**400,
    )

    assert built.session_id == "play-1"
    assert built.season_number is None
    assert built.episode_number is None
    assert built.lifecycle_seq == 0
    assert built.duration is None
    assert built.position is None


@pytest.mark.parametrize(
    ("subtitle", "expected"),
    [
        ({"language": "en", "codec": "srt"}, "en"),
        ({"language": ""}, None),
        ({"language": None}, None),
        ({"codec": "pgs"}, None),
        ({}, None),
        (None, None),
        ("eng", None),
        (["eng"], None),
    ],
)
def test_session_reads_the_subtitle_language_from_the_subtitle_object(
    subtitle: Any, expected: str | None
) -> None:
    """Only an object carries a language; null and other shapes mean no subtitle."""
    assert session(subtitle=subtitle).subtitle_language == expected


def test_session_prefers_the_full_client_label() -> None:
    """The full label names the app version; the short one is the fallback."""
    assert session(client_label="Silo TV", client_label_full="Silo TV 3.4").client_label == (
        "Silo TV 3.4"
    )
    assert session(client_label="Silo TV", client_label_full="").client_label == "Silo TV"
    assert session(client_label="Silo TV").client_label == "Silo TV"


def test_session_prefers_the_effective_play_method() -> None:
    """What the server ended up doing counts, not what the player asked for."""
    assert session(play_method="direct", effective_play_method="remux").play_method == "remux"
    assert session(play_method="direct", effective_play_method=None).play_method == "direct"
    assert session(play_method="direct").play_method == "direct"


def test_session_keeps_the_reasons_in_their_order_and_each_once() -> None:
    """Silo puts what weighs most first, so the order says something."""
    sent = ["subtitle_burn_in", "audio_codec_unsupported", "subtitle_burn_in", "resolution_limit"]

    built = session(adaptation_reasons=sent)

    assert built.adaptation_reasons == (
        "subtitle_burn_in",
        "audio_codec_unsupported",
        "resolution_limit",
    )
    assert built.play_method_reasons == list(built.adaptation_reasons)


def test_a_reason_of_a_newer_server_is_kept_but_not_told() -> None:
    """There is no text for it. The diagnostics have it, so that one can be written."""
    built = session(adaptation_reasons=["moon_phase", "bandwidth_limit"])

    assert "moon_phase" not in ADAPTATION_REASONS
    assert built.adaptation_reasons == ("moon_phase", "bandwidth_limit")
    assert built.play_method_reasons == ["bandwidth_limit"]


@pytest.mark.parametrize(
    "junk",
    [
        None,
        "bandwidth_limit",
        {"bandwidth_limit": True},
        7,
        [],
        [None, 7, True, ["bandwidth_limit"], {"reason": "bandwidth_limit"}],
        ["", "Bandwidth_Limit", "bandwidth limit", "http://192.0.2.7/", "b" * 65],
    ],
)
def test_session_drops_reasons_that_are_no_words(junk: Any) -> None:
    """Diagnostics show these, so free text does not get in."""
    built = session(adaptation_reasons=junk)

    assert built.adaptation_reasons == ()
    assert built.play_method_reasons == []


@pytest.mark.parametrize("unknown", [None, 0, "", "tall", False])
def test_a_height_or_a_layout_of_nothing_is_unknown(unknown: Any) -> None:
    """No picture is 0 lines high, and no sound has 0 channels."""
    built = session(source_video_height=unknown, target_audio_channels=unknown)

    assert built.source_video_height is None
    assert built.target_audio_channels is None


@pytest.mark.parametrize(
    ("row", "video", "audio"),
    [
        pytest.param(
            {"video_decision": "transcode", "audio_decision": "transcode"}, True, True, id="both"
        ),
        pytest.param(
            {
                "effective_play_method": "remux",
                "video_decision": "remux",
                "audio_decision": "remux",
                "target_video_codec": "copy",
                "target_audio_codec": "copy",
            },
            False,
            False,
            id="repackaged",
        ),
        pytest.param(
            {
                "effective_play_method": "direct_stream",
                "video_decision": "remux",
                "audio_decision": "transcode",
                "target_video_codec": "copy",
                "target_audio_codec": "aac",
            },
            False,
            True,
            id="only the sound",
        ),
        pytest.param(
            {"video_decision": "direct", "audio_decision": "direct"}, False, False, id="direct"
        ),
        # Without the decisions, what else the row says has to do.
        pytest.param(
            {"play_method": "transcode", "transcode_audio": True}, True, True, id="no decisions"
        ),
        pytest.param(
            {"play_method": "transcode", "target_video_codec": "Copy"},
            False,
            False,
            id="no decisions, copied",
        ),
        pytest.param({"play_method": "direct"}, False, False, id="no decisions, direct"),
        pytest.param(
            {"effective_play_method": "direct_stream"},
            False,
            True,
            id="no decisions, direct stream",
        ),
        pytest.param(
            {"effective_play_method": "direct_stream", "target_audio_codec": "Copy"},
            False,
            False,
            id="no decisions, sound copied",
        ),
        pytest.param(
            {"effective_play_method": "direct_stream", "audio_decision": "remux"},
            False,
            False,
            id="the decision outweighs the method",
        ),
        pytest.param({}, False, False, id="nothing"),
    ],
)
def test_what_is_only_copied_is_not_converted(
    row: dict[str, Any], video: bool, audio: bool
) -> None:
    """A copied picture has a target as well, and that must not pass for a conversion."""
    built = SiloSession.from_api(row)

    assert built.converts_video is video
    assert built.converts_audio is audio


def test_session_flags_are_read_as_booleans() -> None:
    """Missing flags are off; the row's own booleans are kept."""
    on = session(is_paused=True, is_jellyfin_client=True, has_playback_control=True)
    off = session(is_paused=False, is_jellyfin_client=False, has_playback_control=False)

    assert (on.is_paused, on.is_jellyfin_client, on.has_playback_control) == (True, True, True)
    assert (off.is_paused, off.is_jellyfin_client, off.has_playback_control) == (
        False,
        False,
        False,
    )


def test_position_updated_at_is_the_rows_own_when_it_has_one() -> None:
    """A newer server says when the position was measured."""
    built = session(
        position_updated_at="2026-12-20T18:31:10Z",
        updated_at="2026-12-20T18:31:12Z",
    )

    assert built.position_updated_at == datetime(2026, 12, 20, 18, 31, 10, tzinfo=UTC)
    assert built.updated_at == datetime(2026, 12, 20, 18, 31, 12, tzinfo=UTC)


@pytest.mark.parametrize("measured", [None, "", "not a time", 1766255470])
def test_position_updated_at_falls_back_to_updated_at(measured: Any) -> None:
    """An older server does not report it, so the row's last update stands in."""
    row = {"updated_at": "2026-12-20T18:31:12Z"}
    if measured is not None:
        row["position_updated_at"] = measured

    assert SiloSession.from_api(row).position_updated_at == datetime(
        2026, 12, 20, 18, 31, 12, tzinfo=UTC
    )


def test_position_updated_at_is_none_without_any_timestamp() -> None:
    """With neither timestamp there is nothing to fall back to."""
    assert session(position_seconds=12.0).position_updated_at is None


def test_profile_key_pairs_the_account_with_the_profile() -> None:
    """Profile ids repeat across accounts, so the key holds both."""
    assert session(user_id="17", profile_id="p-1").profile_key == ("17", "p-1")
    assert session(user_id="18", profile_id="p-1").profile_key != ("17", "p-1")


@pytest.mark.parametrize(
    ("method", "expected"),
    [
        ("transcode", True),
        ("Transcode", True),
        ("direct_stream", True),
        ("direct", False),
        ("remux", False),
        (None, False),
    ],
)
def test_is_transcoding_follows_the_play_method(method: str | None, expected: bool) -> None:
    """A transcode converts the stream, and a direct stream converts its audio."""
    assert session(effective_play_method=method).is_transcoding is expected


def test_is_transcoding_uses_the_effective_method_over_the_requested_one() -> None:
    """A player that asked for a direct stream may still be given a transcode."""
    assert session(play_method="direct", effective_play_method="transcode").is_transcoding is True
    assert session(play_method="transcode", effective_play_method="direct").is_transcoding is False


def test_is_transcoding_counts_converted_audio_whatever_the_method() -> None:
    """A remux that converts the audio is work for the server, too."""
    remux = session(effective_play_method="remux", transcode_audio=True)
    assert (remux.transcode_audio, remux.is_transcoding) == (True, True)
    untouched = session(effective_play_method="remux", transcode_audio=False)
    assert (untouched.transcode_audio, untouched.is_transcoding) == (False, False)
    assert session(transcode_audio=None).transcode_audio is False


@pytest.mark.parametrize(
    ("location", "expected"),
    [("remote", True), ("local", False), (None, False), ("", False), ("Remote", False)],
)
def test_is_remote_only_for_the_remote_stream_location(
    location: str | None, expected: bool
) -> None:
    """The contract's two values are ``local`` and ``remote``; anything else is not remote."""
    assert session(stream_location=location).is_remote is expected


@pytest.mark.parametrize(
    ("duration", "position", "expected"),
    [
        (5400, 1350, 25.0),
        (5400, 0, 0.0),
        (5400, 5400, 100.0),
        (3, 1, 33.3),
        (3, 2, 66.7),
        # A position past the end or before the start stays within 0 and 100.
        (5400, 6000, 100.0),
        (5400, -30, 0.0),
        # Without a duration, or without a position, there is no percentage.
        (None, 1350, None),
        (0, 1350, None),
        (5400, None, None),
        (None, None, None),
    ],
)
def test_progress_percent(
    duration: float | None, position: float | None, expected: float | None
) -> None:
    """The position as a share of the duration, rounded to one decimal."""
    built = session(file_duration=duration, position_seconds=position)

    assert built.progress_percent == expected


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"media_title": "Granite Tide"}, "Granite Tide"),
        ({}, None),
        (
            {
                "series_title": "Harbor Lights",
                "season_number": 2,
                "episode_number": 7,
                "media_title": "The Long Thaw",
            },
            "Harbor Lights S02E07 - The Long Thaw",
        ),
        (
            {
                "series_title": "Harbor Lights",
                "season_number": 12,
                "episode_number": 105,
                "media_title": "Low Water",
            },
            "Harbor Lights S12E105 - Low Water",
        ),
        (
            {
                "series_title": "Harbor Lights",
                "season_number": 0,
                "episode_number": 3,
                "media_title": "Behind the Scenes",
            },
            "Harbor Lights S00E03 - Behind the Scenes",
        ),
        # Without both numbers there is no marker, only the two titles.
        (
            {"series_title": "Harbor Lights", "media_title": "The Long Thaw"},
            "Harbor Lights - The Long Thaw",
        ),
        (
            {"series_title": "Harbor Lights", "season_number": 2, "media_title": "The Long Thaw"},
            "Harbor Lights - The Long Thaw",
        ),
        # An episode without a title of its own is not named twice.
        (
            {"series_title": "Harbor Lights", "season_number": 2, "episode_number": 7},
            "Harbor Lights S02E07",
        ),
        (
            {
                "series_title": "Harbor Lights",
                "season_number": 2,
                "episode_number": 7,
                "media_title": "Harbor Lights",
            },
            "Harbor Lights S02E07",
        ),
        ({"series_title": "Harbor Lights"}, "Harbor Lights"),
    ],
)
def test_display_title(row: dict[str, Any], expected: str | None) -> None:
    """A movie shows its title, an episode its series, numbers and title."""
    assert SiloSession.from_api(row).display_title == expected


def test_activity_rank_puts_playing_above_paused_and_newer_above_older() -> None:
    """The rank is (playing, time of the last update)."""
    moment = datetime(2026, 12, 20, 18, 30, tzinfo=UTC)
    playing = session(is_paused=False, updated_at="2026-12-20T18:30:00Z")
    paused = session(is_paused=True, updated_at="2026-12-20T18:30:00Z")

    assert playing.activity_rank() == (1, moment.timestamp())
    assert paused.activity_rank() == (0, moment.timestamp())
    assert session(is_paused=False).activity_rank() == (1, 0.0)


def test_select_session_prefers_the_one_that_plays() -> None:
    """A paused session does not hide one that plays, even when it was updated later."""
    paused = session(session_id="paused", is_paused=True, updated_at="2026-12-20T19:00:00Z")
    playing = session(session_id="playing", is_paused=False, updated_at="2026-12-20T18:00:00Z")

    assert select_session([paused, playing]) is playing
    assert select_session([playing, paused]) is playing


def test_select_session_prefers_the_latest_update_among_equals() -> None:
    """Of two sessions that both play, the one updated last is shown."""
    older = session(session_id="older", updated_at="2026-12-20T18:00:00Z")
    newer = session(session_id="newer", updated_at="2026-12-20T18:00:01Z")
    undated = session(session_id="undated")

    assert select_session([older, newer, undated]) is newer
    assert select_session([undated, newer, older]) is newer
    assert select_session([undated, older]) is older


def test_select_session_keeps_the_first_of_two_with_the_same_rank() -> None:
    """A tie does not flip between refreshes as long as the order is the same."""
    first = session(session_id="first", updated_at="2026-12-20T18:00:00Z")
    second = session(session_id="second", updated_at="2026-12-20T18:00:00Z")

    assert select_session([first, second]) is first


def test_select_session_of_one_and_of_none() -> None:
    """One session is the choice; no sessions give None."""
    only = session(session_id="only", is_paused=True)

    assert select_session([only]) is only
    assert select_session([]) is None


# ------------------------------------------------------------------ SiloProfile


def test_profile_from_an_account_profile_row() -> None:
    """A row of ``GET /profiles`` or of an administrator's profile list."""
    row = {
        "id": "p-ines-2",
        "name": "Ines",
        "is_primary": True,
        "is_child": False,
        "has_pin": True,
        "avatar_url": "/api/v2/artwork/avatars/ines.png?exp=1924992000&sig=77aa",
    }

    profile = SiloProfile.from_api(row, user_id="17", username="ines")

    assert profile == SiloProfile(
        user_id="17",
        username="ines",
        profile_id="p-ines-2",
        name="Ines",
        is_primary=True,
        is_child=False,
        avatar_url="/api/v2/artwork/avatars/ines.png?exp=1924992000&sig=77aa",
    )
    assert profile.key == ("17", "p-ines-2")


def test_profile_from_a_device_profile_row() -> None:
    """A device lists its profiles under ``profile_id`` and ``profile_name``."""
    row = {"profile_id": "p-child-1", "profile_name": "Tine", "override_count": 0}

    profile = SiloProfile.from_api(row, user_id="17", username="ines")

    assert profile == SiloProfile(
        user_id="17", username="ines", profile_id="p-child-1", name="Tine"
    )


def test_profile_prefers_id_and_name_over_the_device_row_members() -> None:
    """A row that has both spellings is read by the profile's own."""
    row = {"id": "p-1", "profile_id": "p-other", "name": "Ines", "profile_name": "Other"}

    profile = SiloProfile.from_api(row, user_id="17", username=None)

    assert (profile.profile_id, profile.name) == ("p-1", "Ines")


@pytest.mark.parametrize(
    ("row", "username", "expected"),
    [
        ({"id": "p-1", "name": ""}, "ines", "ines"),
        ({"id": "p-1"}, "ines", "ines"),
        ({"id": "p-1"}, None, "p-1"),
        ({"id": "p-1", "name": None, "profile_name": "Tine"}, "ines", "Tine"),
        ({}, None, ""),
    ],
)
def test_profile_name_falls_back_to_the_username_then_the_id(
    row: dict[str, Any], username: str | None, expected: str
) -> None:
    """A profile always has a name to show, as long as anything is known about it."""
    assert SiloProfile.from_api(row, user_id="17", username=username).name == expected


def test_profile_from_an_odd_row() -> None:
    """Numeric ids become strings and missing flags are off."""
    profile = SiloProfile.from_api({"id": 42, "is_child": 1}, user_id="17", username=None)

    assert profile == SiloProfile(
        user_id="17", username=None, profile_id="42", name="42", is_child=True
    )
    assert SiloProfile.from_api({}, user_id="17", username=None).key == ("17", "")


def test_a_profile_is_enabled_unless_its_account_is_not() -> None:
    """The row does not say it; whoever read the account does."""
    row = {"id": "p-1", "name": "Ines"}

    assert SiloProfile.from_api(row, user_id="17", username="ines").enabled is True
    disabled = SiloProfile.from_api(row, user_id="17", username="ines", enabled=False)
    assert disabled.enabled is False
    assert disabled.key == ("17", "p-1")


# ------------------------------------------------------------------ SiloLibrary


def test_library_from_an_administrator_row() -> None:
    """A row of ``GET /libraries`` carries the time of the last scan."""
    row = {
        "id": "4",
        "name": "Films",
        "type": "movies",
        "enabled": True,
        "paths": ["/srv/media/films"],
        "last_scanned_at": "2026-12-19T03:00:00Z",
    }

    assert SiloLibrary.from_api(row) == SiloLibrary(
        library_id="4",
        name="Films",
        library_type="movies",
        last_scanned_at=datetime(2026, 12, 19, 3, 0, tzinfo=UTC),
    )


def test_library_from_a_user_row() -> None:
    """A row of ``GET /user/libraries`` has no scan time."""
    row = {"id": "4", "name": "Films", "type": "movies", "sort_order": 0}

    assert SiloLibrary.from_api(row) == SiloLibrary(
        library_id="4", name="Films", library_type="movies", last_scanned_at=None
    )


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"id": 4}, SiloLibrary(library_id="4", name="4", library_type=None)),
        ({"id": "4", "name": ""}, SiloLibrary(library_id="4", name="4", library_type=None)),
        ({}, SiloLibrary(library_id="", name="", library_type=None)),
        (
            {"id": "4", "name": "Films", "type": "", "last_scanned_at": "never"},
            SiloLibrary(library_id="4", name="Films", library_type=None),
        ),
    ],
)
def test_library_from_an_odd_row(row: dict[str, Any], expected: SiloLibrary) -> None:
    """A library without a name is called by its id; bad values are dropped."""
    assert SiloLibrary.from_api(row) == expected
