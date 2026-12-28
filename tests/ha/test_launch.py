"""Starting a title on a TV: from the action to the session that proves it.

No real TV takes part here. The launchers are entries in the entity registry with a
state, and what they are sent is read off Home Assistant's own bus. Its
``media_player.play_media`` finds no entity behind them and does nothing, which
is what a TV that does not react looks like. ``androidtv.adb_command`` is a
stand-in action.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from homeassistant.components.media_player import MediaPlayerEntityFeature as Feature
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import Context, Event, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.silomatic import media_player
from tests.fake_silo import MONITOR, FakeSilo
from tests.ha.conftest import (
    DOMAIN,
    MockConfigEntry,
    attributes,
    choice,
    connect,
    lifecycle,
    make_entry,
    poll,
    settle,
    setup_entry,
    wait_for,
)

TV = "media_player.silomatic_living_room_tv"
PROFILE = "media_player.silomatic_marta"
MOVIE = "movie-heat"
STARTS = Feature.PLAY_MEDIA | Feature.BROWSE_MEDIA


@pytest.fixture(autouse=True)
def short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nobody wants to wait 20 seconds for a TV that is not there."""
    monkeypatch.setattr(media_player, "START_TIMEOUT", 0.5)
    monkeypatch.setattr(media_player, "START_POLL", 0.05)


def add_launcher(hass: HomeAssistant, platform: str, state: str | None = "idle") -> str:
    """Register the entity of another integration for the same TV."""
    entity = er.async_get(hass).async_get_or_create(
        "media_player", platform, "tv", suggested_object_id=f"{platform}_tv"
    )
    if state is not None:
        hass.states.async_set(entity.entity_id, state)
    return entity.entity_id


async def paired(
    hass: HomeAssistant,
    silo: FakeSilo,
    launcher: str,
    key: str | None = None,
    app_id: str | None = None,
    **options: Any,
) -> MockConfigEntry:
    """An entry whose TV has played before and is idle now."""
    silo.add_device("Living room TV", device_id="tv-1")
    row = silo.add_session(device_id="tv-1", device_platform="android-tv")
    pairing = {"entity_id": launcher} | ({"app_id": app_id} if app_id else {})
    options["launchers"] = {"tv-1": pairing}
    entry = make_entry(silo, key or silo.add_key(), options=options)
    await setup_entry(hass, entry)
    silo.end_session(row["session_id"])
    silo.add_history(row)
    await poll(hass, entry)
    assert hass.states.get(TV).state == "idle"
    return entry


def launches(
    hass: HomeAssistant, launcher: str, then: Callable[[], Any] | None = None
) -> list[Event]:
    """Collect the calls that go to a launcher, and do something with each."""
    seen: list[Event] = []

    @callback
    def note(event: Event) -> None:
        if launcher in str(event.data["service_data"].get("entity_id")):
            seen.append(event)
            if then is not None:
                then()

    hass.bus.async_listen(EVENT_CALL_SERVICE, note)
    return seen


def stand_in_adb(hass: HomeAssistant, error: Exception | None = None) -> list[ServiceCall]:
    """Register ``androidtv.adb_command``."""
    calls: list[ServiceCall] = []

    async def handle(call: ServiceCall) -> None:
        calls.append(call)
        if error is not None:
            raise error

    hass.services.async_register("androidtv", "adb_command", handle)
    return calls


async def play(
    hass: HomeAssistant,
    media_id: str = MOVIE,
    media_type: str = "movie",
    context: Context | None = None,
) -> None:
    """Call the action the way an automation does."""
    await hass.services.async_call(
        "media_player",
        "play_media",
        {"entity_id": TV, "media_content_type": media_type, "media_content_id": media_id},
        blocking=True,
        context=context,
    )


def sent(event: Event) -> tuple[str, str, dict[str, Any]]:
    """Action and data of a call, with one way of writing its target."""
    data = dict(event.data["service_data"])
    target = data.pop("entity_id")
    data["entity_id"] = target if isinstance(target, str) else target[0]
    return event.data["domain"], event.data["service"], data


# -------------------------------------------------------------------- features


async def test_only_a_paired_device_can_be_sent_a_title(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    """Idle or playing. The profiles and the other devices stay as they are."""
    launcher = add_launcher(hass, "apple_tv")
    entry = await paired(hass, silo, launcher)
    assert attributes(hass, TV)["supported_features"] == STARTS
    assert attributes(hass, PROFILE)["supported_features"] == 0

    silo.add_session(device_id="tv-1")
    silo.add_session(device_id="tv-2", client_name="Tablet")
    await poll(hass, entry)

    controls = Feature.PAUSE | Feature.PLAY | Feature.STOP
    assert attributes(hass, TV)["supported_features"] == STARTS | controls
    assert attributes(hass, PROFILE)["supported_features"] == controls
    assert attributes(hass, "media_player.silomatic_tablet")["supported_features"] == controls


async def test_a_key_without_the_catalog_starts_but_does_not_browse(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    """The id of a movie is all it takes. A series cannot be looked up."""
    launcher = add_launcher(hass, "apple_tv")
    await paired(hass, silo, launcher, silo.add_key(scopes=(MONITOR,)))
    assert attributes(hass, TV)["supported_features"] == Feature.PLAY_MEDIA

    launches(hass, launcher, lambda: silo.add_session(device_id="tv-1", media_item_id=MOVIE))
    await play(hass)
    with pytest.raises(ServiceValidationError) as refused:
        await play(hass, "series-1", "series")
    assert refused.value.translation_key == "catalog_unavailable"


# ------------------------------------------------------------------- the calls


@pytest.mark.parametrize("platform", ["androidtv_remote", "apple_tv"])
@pytest.mark.parametrize("media_id", [MOVIE, f"silo://play/{MOVIE}", f"silo://item/{MOVIE}"])
async def test_a_link_through_play_media(
    hass: HomeAssistant, silo: FakeSilo, platform: str, media_id: str
) -> None:
    """The exact call, and the end of the wait."""
    launcher = add_launcher(hass, platform)
    await paired(hass, silo, launcher)
    seen = launches(hass, launcher, lambda: silo.add_session(device_id="tv-1", media_item_id=MOVIE))

    await play(hass, media_id)

    assert [sent(event) for event in seen] == [
        (
            "media_player",
            "play_media",
            {
                "entity_id": launcher,
                "media_content_type": "url",
                "media_content_id": f"silo://play/{MOVIE}",
            },
        )
    ]
    # A movie by its id needs no look at the library.
    assert not silo.requests_to("/catalog/items/*")


async def test_a_command_through_the_debug_bridge(hass: HomeAssistant, silo: FakeSilo) -> None:
    launcher = add_launcher(hass, "androidtv")
    await paired(hass, silo, launcher)
    stand_in_adb(hass)
    seen = launches(hass, launcher, lambda: silo.add_session(device_id="tv-1", media_item_id=MOVIE))

    await play(hass)

    assert [sent(event) for event in seen] == [
        (
            "androidtv",
            "adb_command",
            {
                "entity_id": launcher,
                "command": "am start -a android.intent.action.VIEW "
                f"-d 'silo://play/{MOVIE}' org.siloserver.silo",
            },
        )
    ]


async def test_an_app_on_a_roku(hass: HomeAssistant, silo: FakeSilo) -> None:
    launcher = add_launcher(hass, "roku")
    await paired(hass, silo, launcher, app_id="123456")
    seen = launches(hass, launcher, lambda: silo.add_session(device_id="tv-1", media_item_id=MOVIE))

    await play(hass)

    assert [sent(event) for event in seen] == [
        (
            "media_player",
            "play_media",
            {
                "entity_id": launcher,
                "media_content_type": "app",
                "media_content_id": "123456",
                "extra": {"content_id": MOVIE, "media_type": "movie"},
            },
        )
    ]


async def test_a_roku_without_the_app_id(hass: HomeAssistant, silo: FakeSilo) -> None:
    launcher = add_launcher(hass, "roku")
    await paired(hass, silo, launcher)
    seen = launches(hass, launcher)
    with pytest.raises(ServiceValidationError) as refused:
        await play(hass)
    assert refused.value.translation_key == "launcher_without_app"
    assert not seen


@pytest.mark.parametrize(
    "media_id", ["", "a b", "x'; reboot #", "../a", "https://example.org/a", "silo://play/a/b"]
)
async def test_what_is_no_id_goes_nowhere(
    hass: HomeAssistant, silo: FakeSilo, media_id: str
) -> None:
    launcher = add_launcher(hass, "androidtv")
    await paired(hass, silo, launcher)
    calls = stand_in_adb(hass)
    with pytest.raises(ServiceValidationError) as refused:
        await play(hass, media_id)
    assert refused.value.translation_key == "invalid_content_id"
    assert not calls


# ------------------------------------------------------------------ the lookup


@pytest.mark.parametrize("media_type", ["series", "season", "tvshow", "video"])
async def test_a_series_starts_with_its_next_episode(
    hass: HomeAssistant, silo: FakeSilo, media_type: str
) -> None:
    """The library says which, whatever word the caller used for it."""
    silo.add_item("Lights", kind="series", content_id="series-1", play_content_id="episode-7")
    launcher = add_launcher(hass, "roku")
    await paired(hass, silo, launcher, app_id="123456")
    seen = launches(
        hass, launcher, lambda: silo.add_session(device_id="tv-1", media_item_id="episode-7")
    )

    await play(hass, "series-1", media_type)

    (event,) = seen
    assert sent(event)[2]["extra"] == {"content_id": "episode-7", "media_type": "episode"}
    assert len(silo.requests_to("/catalog/items/series-1")) == 1


@pytest.mark.parametrize("fields", [{}, {"play_content_id": ""}, {"play_content_id": "a' b"}])
async def test_a_series_with_nothing_to_play(
    hass: HomeAssistant, silo: FakeSilo, fields: dict[str, str]
) -> None:
    silo.add_item("Lights", kind="series", content_id="series-1", **fields)
    launcher = add_launcher(hass, "apple_tv")
    await paired(hass, silo, launcher)
    seen = launches(hass, launcher)
    with pytest.raises(ServiceValidationError) as refused:
        await play(hass, "series-1", "series")
    assert refused.value.translation_key == "no_episode_to_play"
    assert not seen


@pytest.mark.parametrize("has_pin", [True, False])
async def test_no_title_is_looked_up_as_a_profile_that_is_not_released(
    hass: HomeAssistant, silo: FakeSilo, has_pin: bool
) -> None:
    """The next episode says how far somebody is. A movie by its id says nothing."""
    options = {} if has_pin else choice(silo.owner)
    silo.profiles[silo.owner["id"]][0]["has_pin"] = has_pin
    silo.add_item("Lights", kind="series", content_id="series-1", play_content_id="episode-7")
    launcher = add_launcher(hass, "apple_tv")
    await paired(hass, silo, launcher, **options)
    seen = launches(hass, launcher, lambda: silo.add_session(device_id="tv-1", media_item_id=MOVIE))
    # What played before was read for its end credits.
    await settle(hass)
    silo.clear_requests()

    for media_type in ("series", "video"):
        with pytest.raises(ServiceValidationError) as refused:
            await play(hass, "series-1", media_type)
        assert refused.value.translation_key == "play_not_released"
    assert not silo.requests_to("/catalog/items/*")
    assert not seen

    await play(hass)
    assert len(seen) == 1


async def test_titles_the_library_does_not_give(hass: HomeAssistant, silo: FakeSilo) -> None:
    """A book is no title for a TV, and an unknown id is none at all."""
    silo.add_item("Tides", kind="ebook", content_id="book-1")
    launcher = add_launcher(hass, "apple_tv")
    await paired(hass, silo, launcher)
    seen = launches(hass, launcher)
    with pytest.raises(ServiceValidationError) as refused:
        await play(hass, "book-1", "video")
    assert refused.value.translation_key == "title_not_playable"
    with pytest.raises(HomeAssistantError) as unknown:
        await play(hass, "nothing", "video")
    assert unknown.value.translation_key == "item_not_found"
    assert not seen


# ---------------------------------------------------------------- the launcher


@pytest.mark.parametrize(
    ("state", "key"), [("unavailable", "launcher_unavailable"), (None, "launcher_missing")]
)
async def test_a_launcher_that_cannot_take_a_call(
    hass: HomeAssistant, silo: FakeSilo, state: str | None, key: str
) -> None:
    launcher = add_launcher(hass, "apple_tv", state)
    await paired(hass, silo, launcher)
    seen = launches(hass, launcher)
    with pytest.raises(ServiceValidationError) as refused:
        await play(hass)
    assert refused.value.translation_key == key
    assert refused.value.translation_placeholders == {"launcher": launcher}
    assert not seen


async def test_a_launcher_of_another_integration(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The entity id may have passed to something else since the pairing."""
    launcher = add_launcher(hass, "cast")
    await paired(hass, silo, launcher)
    with pytest.raises(ServiceValidationError) as refused:
        await play(hass)
    assert refused.value.translation_key == "launcher_missing"


@pytest.mark.parametrize(
    ("error", "text"),
    [(HomeAssistantError("not connected"), "not connected"), (RuntimeError(), "RuntimeError")],
)
async def test_a_launcher_that_fails(
    hass: HomeAssistant, silo: FakeSilo, error: Exception, text: str
) -> None:
    """Its own errors and those of its library come out alike."""
    launcher = add_launcher(hass, "androidtv")
    await paired(hass, silo, launcher)
    calls = stand_in_adb(hass, error)
    with pytest.raises(HomeAssistantError) as failed:
        await play(hass)
    assert failed.value.translation_key == "launch_failed"
    assert failed.value.translation_placeholders == {"launcher": launcher, "error": text}
    assert len(calls) == 1


async def test_the_call_is_made_with_the_rights_of_the_caller(
    hass: HomeAssistant, silo: FakeSilo, hass_read_only_user: Any
) -> None:
    """Who may use the Silo player only cannot reach the TV through it."""
    launcher = add_launcher(hass, "apple_tv")
    await paired(hass, silo, launcher)
    seen = launches(hass, launcher)
    hass_read_only_user.mock_policy({"entities": {"entity_ids": {TV: True}}})
    context = Context(user_id=hass_read_only_user.id)

    with pytest.raises(Unauthorized):
        await play(hass, context=context)

    assert [event.context for event in seen] == [context]


# -------------------------------------------------------------------- the wait


async def test_live_updates_end_the_wait(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a read of the sessions."""
    monkeypatch.setattr(media_player, "START_TIMEOUT", 10.0)
    monkeypatch.setattr(media_player, "START_POLL", 10.0)
    launcher = add_launcher(hass, "apple_tv")
    silo.add_device("Living room TV", device_id="tv-1")
    options = {"launchers": {"tv-1": {"entity_id": launcher}}}
    entry = await connect(hass, silo, make_entry(silo, live_key, options=options))
    row = silo.add_session(device_id="tv-1")
    await lifecycle(silo, "started", row)
    await wait_for(lambda: hass.states.get(TV), "the player")
    seen = launches(hass, launcher)

    waiting = hass.async_create_task(play(hass))
    await wait_for(lambda: seen, "the call")
    assert not waiting.done()
    # What it played before says nothing, and neither does another screen.
    await lifecycle(silo, "paused", row)
    await lifecycle(silo, "started", silo.add_session(device_id="tv-2", media_item_id=MOVIE))
    await wait_for(lambda: len(entry.runtime_data.sessions.data) == 2, "the other screen")
    assert not waiting.done()

    await lifecycle(silo, "started", silo.add_session(device_id="tv-1", media_item_id=MOVIE))
    await waiting


async def test_a_tv_that_does_not_start(hass: HomeAssistant, silo: FakeSilo) -> None:
    """It is told once, and the error says that Silo saw nothing."""
    launcher = add_launcher(hass, "apple_tv")
    await paired(hass, silo, launcher)
    seen = launches(hass, launcher)
    with pytest.raises(HomeAssistantError) as failed:
        await play(hass)
    assert failed.value.translation_key == "start_not_confirmed"
    assert len(seen) == 1


# ------------------------------------------------- a title that is there already


async def test_a_tv_that_plays_the_title_already(hass: HomeAssistant, silo: FakeSilo) -> None:
    """Silo's app froze on a real TV when it was sent what it was playing."""
    launcher = add_launcher(hass, "apple_tv")
    await paired(hass, silo, launcher)
    # It began after the last look at the sessions.
    silo.add_session(device_id="tv-1", media_item_id=MOVIE)
    seen = launches(hass, launcher)

    await play(hass)

    assert not seen
    assert not silo.commands


async def test_asking_twice_sends_it_once(hass: HomeAssistant, silo: FakeSilo) -> None:
    launcher = add_launcher(hass, "apple_tv")
    await paired(hass, silo, launcher)
    seen = launches(hass, launcher, lambda: silo.add_session(device_id="tv-1", media_item_id=MOVIE))

    await asyncio.gather(play(hass), play(hass))

    assert len(seen) == 1


async def test_a_paused_title_goes_on(hass: HomeAssistant, silo: FakeSilo) -> None:
    launcher = add_launcher(hass, "apple_tv")
    await paired(hass, silo, launcher)
    row = silo.add_session(device_id="tv-1", media_item_id=MOVIE, is_paused=True)
    seen = launches(hass, launcher)

    await play(hass)

    assert not seen
    assert [(sent["action"], sent["session_id"]) for sent in silo.commands] == [
        ("resume", row["session_id"])
    ]
    assert hass.states.get(TV).state == "playing"


@pytest.mark.parametrize("connected", [False, True])
async def test_a_paused_title_whose_app_is_gone(
    hass: HomeAssistant, silo: FakeSilo, connected: bool
) -> None:
    """The server keeps the session for half an hour, also if the TV was switched off."""
    launcher = add_launcher(hass, "apple_tv")
    await paired(hass, silo, launcher)
    silo.add_session(
        device_id="tv-1", media_item_id=MOVIE, is_paused=True, has_playback_control=connected
    )
    silo.fail("/admin/sessions/*/resume", 409)
    seen = launches(hass, launcher, lambda: silo.add_session(device_id="tv-1", media_item_id=MOVIE))

    await play(hass)

    assert len(seen) == 1


async def test_a_paused_title_that_the_app_opens_again(hass: HomeAssistant, silo: FakeSilo) -> None:
    """It may go on in its old session. Being there is not enough."""
    launcher = add_launcher(hass, "apple_tv")
    await paired(hass, silo, launcher)
    row = silo.add_session(
        device_id="tv-1", media_item_id=MOVIE, is_paused=True, has_playback_control=False
    )
    with pytest.raises(HomeAssistantError) as failed:
        await play(hass)
    assert failed.value.translation_key == "start_not_confirmed"

    launches(hass, launcher, lambda: row.update(is_paused=False))
    await play(hass)


# ----------------------------------------------------------------- diagnostics


async def test_a_pairing_stays_out_of_the_diagnostics(hass: HomeAssistant, silo: FakeSilo) -> None:
    from custom_components.silomatic.diagnostics import async_get_config_entry_diagnostics

    launcher = add_launcher(hass, "apple_tv")
    entry = await paired(hass, silo, launcher)
    text = str(await async_get_config_entry_diagnostics(hass, entry))
    assert launcher not in text
    assert entry.domain == DOMAIN
