"""The players of profiles and devices."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.media_player import (
    DOMAIN as MEDIA_PLAYER,
    MediaPlayerEntityFeature as Feature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
import pytest

from custom_components.ha_silo.media_player import MAX_POSTER_RETRIES, POSTER_RETRY_DELAY
from tests.fake_silo import CONTROL, MONITOR, FakeSilo, timestamp
from tests.ha.conftest import (
    DOMAIN,
    Clock,
    MockConfigEntry,
    attributes,
    connect,
    ha_silo_timers,
    lifecycle,
    make_entry,
    poll,
    setup_entry,
    state_of,
    wait_for,
)

PROFILE = "media_player.ha_silo_marta"
DEVICE = "media_player.ha_silo_living_room_tv"


@pytest.fixture
def television(silo: FakeSilo) -> str:
    """A registered device, whose player is named after it."""
    return silo.add_device("Living room TV", device_id="tv-1")["device_id"]


async def loaded(hass: HomeAssistant, silo: FakeSilo) -> MockConfigEntry:
    """An entry that only polls: an administrator key gets no live updates."""
    return await setup_entry(hass, make_entry(silo, silo.add_key()))


async def command(hass: HomeAssistant, service: str, entity_id: str, **data: Any) -> None:
    """Call one of the media player's own actions."""
    await hass.services.async_call(
        MEDIA_PLAYER, service, {"entity_id": entity_id, **data}, blocking=True
    )


# ------------------------------------------------------------ following a session


async def test_players_follow_the_socket(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, television: str
) -> None:
    """Frames alone move both players through a whole session."""
    await connect(hass, silo, make_entry(silo, live_key))
    assert state_of(hass, PROFILE) == "idle"
    assert hass.states.get(DEVICE) is None
    silo.clear_requests()

    row = silo.add_session(device_id=television, client_name="Silo TV")
    await lifecycle(silo, "started", row)
    await wait_for(lambda: hass.states.get(DEVICE), "the player of the device")
    assert state_of(hass, PROFILE) == "playing"
    assert state_of(hass, DEVICE) == "playing"
    assert attributes(hass, PROFILE)["media_title"] == "Granite Tide"
    assert attributes(hass, PROFILE)["device"] == "Living room TV"
    assert attributes(hass, DEVICE)["profile"] == "Marta"
    assert attributes(hass, DEVICE)["app_name"] == "Silo TV"
    # The cards need the one, and the history needs neither.
    shown = hass.states.get(DEVICE)
    assert {"session_id", "user"} <= shown.attributes.keys()
    assert {"session_id", "user"} <= shown.state_info["unrecorded_attributes"]

    await lifecycle(silo, "paused", row)
    await wait_for(lambda: state_of(hass, PROFILE) == "paused", "the pause")
    assert state_of(hass, DEVICE) == "paused"

    await lifecycle(silo, "resumed", row)
    await wait_for(lambda: state_of(hass, PROFILE) == "playing", "the resume")

    row["media_file_id"], row["media_title"] = "70999", "Granite Tide 2"
    await lifecycle(silo, "started", row)
    await wait_for(
        lambda: attributes(hass, DEVICE).get("media_title") == "Granite Tide 2", "the next file"
    )

    await lifecycle(silo, "stopped", row, end_reason="stopped")
    await wait_for(lambda: state_of(hass, PROFILE) == "idle", "the end")
    assert state_of(hass, DEVICE) == "idle"
    assert "media_title" not in attributes(hass, PROFILE)
    # None of this was found by reading the list.
    assert not silo.requests_to("/admin/sessions")


async def test_players_follow_the_polling(
    hass: HomeAssistant, silo: FakeSilo, television: str
) -> None:
    """Without the socket the list alone does the same."""
    entry = await loaded(hass, silo)
    row = silo.add_session(device_id=television)
    await poll(hass, entry)
    assert state_of(hass, PROFILE) == "playing"
    assert state_of(hass, DEVICE) == "playing"

    row["is_paused"] = True
    await poll(hass, entry)
    assert state_of(hass, PROFILE) == "paused"

    row["is_paused"] = False
    await poll(hass, entry)
    assert state_of(hass, DEVICE) == "playing"

    row["media_file_id"], row["media_title"] = "70999", "Granite Tide 2"
    await poll(hass, entry)
    assert attributes(hass, PROFILE)["media_title"] == "Granite Tide 2"

    silo.end_session(row["session_id"])
    silo.add_history(row)
    await poll(hass, entry)
    assert state_of(hass, PROFILE) == "idle"
    assert state_of(hass, DEVICE) == "idle"


async def test_an_episode_is_described(hass: HomeAssistant, silo: FakeSilo) -> None:
    """Series, season and episode have places of their own in Home Assistant."""
    silo.add_session(
        media_type="episode",
        media_title="Pilot",
        series_title="Harbor Lights",
        season_number=1,
        episode_number=2,
        file_duration=2700,
    )
    await loaded(hass, silo)

    shown = attributes(hass, PROFILE)
    assert shown["media_content_type"] == "tvshow"
    assert shown["media_title"] == "Pilot"
    assert shown["media_series_title"] == "Harbor Lights"
    assert shown["media_season"] == "1"
    assert shown["media_episode"] == "2"
    assert shown["media_duration"] == 2700


async def test_a_converted_stream_tells_what_it_becomes_and_why(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    """With the reasons ha-silo has a text for, and in Silo's order."""
    silo.add_session(
        play_method="transcode",
        effective_play_method="transcode",
        adaptation_reasons=["resolution_limit", "moon_phase", "audio_channels_unsupported"],
        video_decision="transcode",
        audio_decision="transcode",
        transcode_audio=True,
        source_video_codec="hevc",
        source_video_resolution="2160p",
        source_video_height=1606,
        source_audio_codec="eac3",
        source_audio_channels=6,
        target_video_codec="h264",
        target_resolution="804p",
        target_audio_codec="aac",
        target_audio_channels=2,
    )
    await loaded(hass, silo)

    shown = attributes(hass, PROFILE)
    assert shown["play_method"] == "transcode"
    assert shown["play_method_reasons"] == ["resolution_limit", "audio_channels_unsupported"]
    assert (shown["resolution"], shown["video_height"]) == ("2160p", 1606)
    assert shown["transcode_video_codec"] == "h264"
    assert shown["transcode_resolution"] == "804p"
    assert shown["transcode_audio_codec"] == "aac"
    assert shown["transcode_audio_channels"] == 2
    # It explains the moment. A list in every state would only fill the database.
    info = hass.states.get(PROFILE).state_info
    assert "play_method_reasons" in info["unrecorded_attributes"]


@pytest.mark.parametrize(
    ("method", "audio", "becomes"),
    [
        ("remux", "copy", {}),
        ("direct_stream", "aac", {"transcode_audio_codec": "aac"}),
    ],
)
async def test_what_silo_only_copies_becomes_nothing_else(
    hass: HomeAssistant, silo: FakeSilo, method: str, audio: str, becomes: dict[str, str]
) -> None:
    """Silo names a target for a copied picture too, even one of another class."""
    silo.add_session(
        play_method="remux",
        effective_play_method=method,
        adaptation_reasons=["container_unsupported"],
        video_decision="remux",
        audio_decision="transcode" if becomes else "remux",
        transcode_audio=bool(becomes),
        source_video_codec="hevc",
        source_video_resolution="2160p",
        source_audio_codec="eac3",
        target_video_codec="copy",
        target_resolution="1080p",
        target_audio_codec=audio,
    )
    await loaded(hass, silo)

    shown = attributes(hass, PROFILE)
    assert shown["play_method"] == method
    assert shown["play_method_reasons"] == ["container_unsupported"]
    assert {name: shown[name] for name in shown if name.startswith("transcode_")} == becomes


async def test_the_dialog_stays_the_one_of_home_assistant(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    """The cards add the stream details to it, and the state must not ask for them.

    A page that was opened before an update does not know the element that
    ``custom_ui_more_info`` names, and shows an empty dialog in its place.
    """
    silo.add_session()
    await loaded(hass, silo)

    assert "custom_ui_more_info" not in attributes(hass, PROFILE)


async def test_the_playing_session_wins(hass: HomeAssistant, silo: FakeSilo) -> None:
    """One profile on two screens shows the one that is running."""
    silo.add_session(media_title="Running")
    silo.add_session(media_title="Waiting", is_paused=True)
    await loaded(hass, silo)

    assert state_of(hass, PROFILE) == "playing"
    assert attributes(hass, PROFILE)["media_title"] == "Running"
    assert attributes(hass, PROFILE)["session_count"] == 2


async def test_a_new_profile_gets_a_player(hass: HomeAssistant, silo: FakeSilo) -> None:
    """A profile that plays before the directory is read again is not missed."""
    entry = await loaded(hass, silo)
    guest = silo.add_profile("Guest")
    silo.add_session(profile=guest)

    await poll(hass, entry)

    assert state_of(hass, "media_player.ha_silo_guest") == "playing"
    assert state_of(hass, "notify.ha_silo_guest") == "unknown"
    assert state_of(hass, PROFILE) == "idle"


async def test_profiles_of_one_name_are_told_apart(hass: HomeAssistant, silo: FakeSilo) -> None:
    """Two accounts may both have a profile called Marta."""
    silo.add_user("ines", profiles=("Marta",))
    await loaded(hass, silo)

    assert state_of(hass, "media_player.ha_silo_marta_marta") == "idle"
    assert state_of(hass, "media_player.ha_silo_marta_ines") == "idle"


# --------------------------------------------------------------------- commands


@pytest.mark.parametrize(
    ("scopes", "lane", "features"),
    [
        pytest.param((), True, Feature.PAUSE | Feature.PLAY | Feature.STOP, id="everything"),
        pytest.param((), False, Feature.STOP, id="player without a live connection"),
        pytest.param((MONITOR,), True, Feature(0), id="key that may only watch"),
        pytest.param(
            (MONITOR, CONTROL), True, Feature.PAUSE | Feature.PLAY | Feature.STOP, id="monitoring"
        ),
    ],
)
async def test_features_follow_the_rights_and_the_player(
    hass: HomeAssistant,
    silo: FakeSilo,
    scopes: tuple[str, ...],
    lane: bool,
    features: Feature,
) -> None:
    """Buttons that cannot work are not shown."""
    silo.add_session(has_playback_control=lane)
    await setup_entry(hass, make_entry(silo, silo.add_key(scopes=scopes)))

    assert attributes(hass, PROFILE)["supported_features"] == int(features)


async def test_an_idle_player_has_no_features(hass: HomeAssistant, silo: FakeSilo) -> None:
    """There is nothing to pause."""
    await loaded(hass, silo)

    assert attributes(hass, PROFILE)["supported_features"] == 0
    with pytest.raises(ServiceValidationError):
        await command(hass, "media_pause", PROFILE)
    assert not silo.commands


async def test_pause_resume_and_stop(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The commands reach the session, and the player shows what they did.

    The server ends a session whose player does not confirm a pause or a
    resume in time, so both allow the longest time there is.
    """
    row = silo.add_session()
    entry = await loaded(hass, silo)

    await command(hass, "media_pause", PROFILE)
    await poll(hass, entry)
    assert state_of(hass, PROFILE) == "paused"
    await command(hass, "media_play", PROFILE)
    await poll(hass, entry)
    assert state_of(hass, PROFILE) == "playing"
    await command(hass, "media_stop", PROFILE)
    silo.add_history(row)
    await poll(hass, entry)
    assert state_of(hass, PROFILE) == "idle"

    assert [(sent["action"], sent.get("deadline_ms")) for sent in silo.commands] == [
        ("pause", 10000),
        ("resume", 10000),
        ("stop", None),
    ]
    assert {sent["session_id"] for sent in silo.commands} == {row["session_id"]}


async def test_stop_works_without_a_live_connection(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The server ends the session by itself; a pause needs the player."""
    silo.add_session(has_playback_control=False)
    await loaded(hass, silo)

    with pytest.raises(ServiceValidationError):
        await command(hass, "media_pause", PROFILE)
    await command(hass, "media_stop", PROFILE)

    assert [sent["action"] for sent in silo.commands] == ["stop"]


async def test_terminate(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The integration's own action ends a session for good and gives the reason."""
    row = silo.add_session()
    await loaded(hass, silo)

    await hass.services.async_call(
        DOMAIN,
        "terminate_session",
        {"entity_id": PROFILE, "reason": "Bedtime"},
        blocking=True,
    )

    assert silo.commands == [
        {"session_id": row["session_id"], "action": "terminate", "reason": "Bedtime"}
    ]


async def test_terminate_without_a_session(hass: HomeAssistant, silo: FakeSilo) -> None:
    """An idle player says so."""
    await loaded(hass, silo)

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "terminate_session", {"entity_id": PROFILE}, blocking=True
        )

    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == "no_session"


async def test_terminate_with_a_key_that_may_only_watch(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    """The action exists for every player, so it has to say what is missing."""
    silo.add_session()
    await setup_entry(hass, make_entry(silo, silo.add_key(scopes=(MONITOR,))))

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "terminate_session", {"entity_id": PROFILE}, blocking=True
        )

    assert err.value.translation_key == "control_unavailable"


@pytest.mark.parametrize(
    ("fault", "key"),
    [
        ({"status": 409, "headers": {"X-Silo-Latest-Sequence": "99"}}, "command_superseded"),
        ({"status": 409}, "no_live_control"),
        ({"status": 409, "code": "idempotency_conflict"}, "command_failed"),
        ({"status": 404}, "session_gone"),
        ({"status": 403}, "control_denied"),
        ({"status": 503}, "command_failed"),
    ],
)
async def test_errors_of_the_server_are_translated(
    hass: HomeAssistant, silo: FakeSilo, fault: dict[str, Any], key: str
) -> None:
    """Each refusal has a message of its own."""
    silo.add_session()
    await loaded(hass, silo)
    silo.fail("/admin/sessions/*/pause", **fault)

    with pytest.raises(HomeAssistantError) as err:
        await command(hass, "media_pause", PROFILE)

    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == key
    assert state_of(hass, PROFILE) == "playing"


# --------------------------------------------------------------------- position


async def test_the_position_is_rewritten_only_when_it_jumps(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    """The frontend counts by itself; a new state every poll would fill the database."""
    start = dt_util.utcnow().replace(microsecond=0) - timedelta(minutes=10)

    def report(position: float, after: float) -> None:
        row["position_seconds"] = position
        row["position_updated_at"] = timestamp(start + timedelta(seconds=after))

    row = silo.add_session()
    report(100, 0)
    entry = await loaded(hass, silo)
    first = attributes(hass, PROFILE)
    assert first["media_position"] == 100
    assert first["media_position_updated_at"] == start

    # Ten seconds later ten seconds further, give or take: as expected.
    report(111, 10)
    await poll(hass, entry)
    shown = attributes(hass, PROFILE)
    assert shown["media_position"] == 100
    assert shown["media_position_updated_at"] == start

    # Somebody skipped ahead.
    report(900, 20)
    await poll(hass, entry)
    shown = attributes(hass, PROFILE)
    assert shown["media_position"] == 900
    assert shown["media_position_updated_at"] == start + timedelta(seconds=20)


async def test_a_pause_is_not_counted_as_playback(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """After a resume the position counts from the resume, not from an older report."""
    old = dt_util.utcnow() - timedelta(minutes=10)
    await connect(hass, silo, make_entry(silo, live_key))
    row = silo.add_session(position_seconds=100, position_updated_at=timestamp(old))
    await lifecycle(silo, "started", row)
    await wait_for(lambda: state_of(hass, PROFILE) == "playing", "the start")
    await lifecycle(silo, "paused", row)
    await wait_for(lambda: state_of(hass, PROFILE) == "paused", "the pause")
    before: datetime = dt_util.utcnow()

    await lifecycle(silo, "resumed", row)
    await wait_for(lambda: state_of(hass, PROFILE) == "playing", "the resume")

    shown = attributes(hass, PROFILE)
    assert shown["media_position"] == 100
    assert shown["media_position_updated_at"] >= before


async def test_a_pause_does_not_set_the_position_back(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The server gives the last report the time of the pause, as if it were new."""
    reported = dt_util.utcnow() - timedelta(seconds=15)
    silo.add_session(position_seconds=100, updated_at=timestamp(reported))
    entry = await loaded(hass, silo)

    await command(hass, "media_pause", PROFILE)
    await poll(hass, entry)

    assert state_of(hass, PROFILE) == "paused"
    paused_at = attributes(hass, PROFILE)["media_position"]
    assert 114 <= paused_at <= 125

    await command(hass, "media_play", PROFILE)
    await poll(hass, entry)
    assert state_of(hass, PROFILE) == "playing"
    assert attributes(hass, PROFILE)["media_position"] == paused_at


async def test_a_newer_report_from_before_the_pause_changes_nothing(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    """The server can have one that nobody has read here, and gives it the time of the pause."""
    reported = dt_util.utcnow() - timedelta(seconds=25)
    row = silo.add_session(position_seconds=100, updated_at=timestamp(reported))
    entry = await loaded(hass, silo)
    await command(hass, "media_pause", PROFILE)
    await poll(hass, entry)
    paused_at = attributes(hass, PROFILE)["media_position"]
    assert 124 <= paused_at <= 135

    row["position_seconds"] = 110
    await poll(hass, entry)
    assert attributes(hass, PROFILE)["media_position"] == paused_at

    # What is remembered for this goes with the session.
    assert list(entry.runtime_data.sessions.commanded) == [row["session_id"]]
    silo.add_history(row)
    silo.end_session(row["session_id"])
    await poll(hass, entry)
    assert state_of(hass, PROFILE) == "idle"
    assert not entry.runtime_data.sessions.commanded


# ----------------------------------------------------------------------- poster


async def test_the_poster_comes_through_home_assistant(
    hass: HomeAssistant, silo: FakeSilo, hass_client: Any
) -> None:
    """The signed link stays between Home Assistant and Silo."""
    link = silo.add_artwork("posters/m1", b"\xff\xd8poster", "image/jpeg")
    row = silo.add_session(media_item_id="m1", poster_url=link)
    entry = await loaded(hass, silo)
    picture = attributes(hass, PROFILE)["entity_picture"]
    assert picture.startswith(f"/api/media_player_proxy/{PROFILE}")
    assert "sig=" not in picture
    client = await hass_client()

    response = await client.get(picture)

    assert response.status == 200
    assert await response.read() == b"\xff\xd8poster"
    assert response.headers["Content-Type"].startswith("image/jpeg")

    # The server signs a link anew in every list. The picture is the same.
    row["poster_url"] = silo.add_artwork("posters/m1", b"\xff\xd8poster", "image/jpeg")
    row["position_seconds"] = 60.0
    await poll(hass, entry)
    assert attributes(hass, PROFILE)["entity_picture"] == picture


async def test_the_poster_is_a_large_one_from_the_library(
    hass: HomeAssistant, silo: FakeSilo, hass_client: Any
) -> None:
    """A session links to a small picture, and a card can be all poster."""
    small = silo.add_artwork("posters/small", b"small", "image/webp")
    large = silo.add_artwork("posters/large", b"large", "image/webp")
    silo.add_item("Granite Tide", content_id="m1", poster_url=large)
    silo.add_session(media_item_id="m1", poster_url=small)
    await loaded(hass, silo)
    client = await hass_client()
    silo.clear_requests()

    for _ in range(2):
        response = await client.get(attributes(hass, PROFILE)["entity_picture"])
        assert response.status == 200
        assert await response.read() == b"large"

    # Asked for once, in the size that a wide card needs.
    widths = [title.query.get("poster_width") for title in silo.requests_to("/catalog/items/m1")]
    assert widths.count("1000") == 1
    assert len(silo.requests_to("/artwork/*")) == 1


async def test_an_episode_never_shows_a_frame_of_itself_as_its_poster(
    hass: HomeAssistant, silo: FakeSilo, hass_client: Any
) -> None:
    """The library offers the still first. The poster of the season stands in."""
    silo.add_item(
        "Low Water",
        kind="episode",
        content_id="e1",
        poster_url=silo.add_artwork("e1/still", b"still"),
        poster_is_episode_still=True,
        season_poster_url=silo.add_artwork("season", b"season"),
    )
    link = silo.add_artwork("posters/small", b"small")
    silo.add_session(media_item_id="e1", media_type="episode", poster_url=link)
    await loaded(hass, silo)

    response = await (await hass_client()).get(attributes(hass, PROFILE)["entity_picture"])

    assert await response.read() == b"season"


@pytest.mark.parametrize("reason", ["not in the library", "no poster there", "library fails"])
async def test_without_a_large_poster_the_small_one_is_shown(
    hass: HomeAssistant, silo: FakeSilo, hass_client: Any, reason: str
) -> None:
    """The profile that ha-silo reads the library as may not see every title."""
    if reason != "not in the library":
        silo.add_item("Granite Tide", content_id="m1")
    link = silo.add_artwork("posters/small", b"small", "image/webp")
    silo.add_session(media_item_id="m1", poster_url=link)
    await loaded(hass, silo)
    if reason == "library fails":
        silo.fail("/catalog/items/*", 503)

    response = await (await hass_client()).get(attributes(hass, PROFILE)["entity_picture"])

    assert response.status == 200
    assert await response.read() == b"small"


async def test_a_key_that_only_monitors_shows_the_small_poster(
    hass: HomeAssistant, silo: FakeSilo, hass_client: Any
) -> None:
    """It may not read the library, and is not made to try."""
    silo.add_item("Granite Tide", content_id="m1", poster_url=silo.add_artwork("posters/large"))
    link = silo.add_artwork("posters/small", b"small", "image/webp")
    silo.add_session(media_item_id="m1", poster_url=link)
    await setup_entry(hass, make_entry(silo, silo.add_key(scopes=(MONITOR,))))

    response = await (await hass_client()).get(attributes(hass, PROFILE)["entity_picture"])

    assert await response.read() == b"small"
    assert not silo.requests_to("/catalog/items/*")


async def test_a_poster_that_is_no_picture_is_not_handed_on(
    hass: HomeAssistant, silo: FakeSilo, hass_client: Any
) -> None:
    """Home Assistant serves the answer under its own address."""
    link = silo.add_artwork("posters/m1", b"<script>alert(1)</script>", "text/html")
    silo.add_session(media_item_id="m1", poster_url=link)
    await loaded(hass, silo)
    client = await hass_client()

    response = await client.get(attributes(hass, PROFILE)["entity_picture"])

    assert response.status != 200
    assert b"script" not in await response.read()


async def test_a_failed_poster_gets_a_new_address(
    hass: HomeAssistant, silo: FakeSilo, hass_client: Any
) -> None:
    """The frontend asks once per address, so a failure needs another one."""
    row = silo.add_session(media_item_id="m1", poster_url=silo.add_artwork("posters/m1"))
    entry = await loaded(hass, silo)
    picture = attributes(hass, PROFILE)["entity_picture"]
    client = await hass_client()
    silo.fail("/artwork/*", 503)

    response = await client.get(picture)
    assert response.status != 200

    silo.clear_faults()
    row["position_seconds"] = 60.0
    await poll(hass, entry)
    again = attributes(hass, PROFILE)["entity_picture"]
    assert again != picture
    response = await client.get(again)
    assert response.status == 200


async def test_the_new_address_of_a_poster_needs_no_change_of_the_session(
    hass: HomeAssistant, silo: FakeSilo, hass_client: Any, clock: Clock
) -> None:
    """A film runs for hours without one, and the retries end by themselves."""
    silo.add_session(media_item_id="m1", poster_url=silo.add_artwork("posters/m1"))
    await loaded(hass, silo)
    client = await hass_client()
    silo.fail("/artwork/*", 503)
    seen = [attributes(hass, PROFILE)["entity_picture"]]

    for failure in range(1, MAX_POSTER_RETRIES + 1):
        assert (await client.get(seen[-1])).status != 200
        assert attributes(hass, PROFILE)["entity_picture"] == seen[-1]
        await clock.advance(POSTER_RETRY_DELAY * failure + 1)
        seen.append(attributes(hass, PROFILE)["entity_picture"])
    assert len(set(seen)) == MAX_POSTER_RETRIES + 1

    assert (await client.get(seen[-1])).status != 200
    assert "ha_silo poster retry" not in ha_silo_timers(hass)


# -------------------------------------------------------------------- messages


@pytest.mark.parametrize(
    ("scopes", "lane", "can_show"),
    [((), True, True), ((), False, False), ((MONITOR,), True, False)],
)
async def test_players_say_whether_a_message_would_arrive(
    hass: HomeAssistant, silo: FakeSilo, scopes: tuple[str, ...], lane: bool, can_show: bool
) -> None:
    """It takes the player's live connection and a key that may send."""
    key = silo.add_key(scopes=scopes)
    row = silo.add_session(has_playback_control=lane)
    entry = await setup_entry(hass, make_entry(silo, key))
    assert attributes(hass, PROFILE)["can_show_messages"] is can_show

    # Without the history a session that is gone is held for a while.
    silo.end_session(row["session_id"])
    silo.add_history(row)
    await poll(hass, entry)
    assert state_of(hass, PROFILE) == "idle"
    assert "can_show_messages" not in attributes(hass, PROFILE)


async def test_a_session_without_a_poster(hass: HomeAssistant, silo: FakeSilo) -> None:
    """No poster, no picture: a broken one would be worse."""
    silo.add_session()
    await loaded(hass, silo)

    assert "entity_picture" not in attributes(hass, PROFILE)
