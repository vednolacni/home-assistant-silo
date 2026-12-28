"""The media browser of a paired TV, as Home Assistant's frontend asks for it."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest

from tests.fake_silo import FakeSilo
from tests.ha.conftest import (
    Clock,
    MockConfigEntry,
    choice,
    make_entry,
    poll,
    settle,
    setup_entry,
)
from tests.ha.test_launch import TV, add_launcher


@pytest.fixture(autouse=True)
async def web_server(hass: HomeAssistant, silo: FakeSilo) -> None:
    """A web server, for the commands and the pictures."""
    assert await async_setup_component(hass, "http", {})


async def paired(
    hass: HomeAssistant, silo: FakeSilo, profile: Any = None, user: Any = None, **options: Any
) -> MockConfigEntry:
    """An entry with a paired TV on which somebody is watching."""
    launcher = add_launcher(hass, "apple_tv")
    silo.add_device("Living room TV", device_id="tv-1")
    silo.add_session(device_id="tv-1", profile=profile, user=user)
    options["launchers"] = {"tv-1": {"entity_id": launcher}}
    return await setup_entry(hass, make_entry(silo, silo.add_key(), options=options))


async def ask(client: Any, item: dict[str, Any] | None = None) -> dict[str, Any]:
    """Open the root, or an item of an earlier answer."""
    message = {"type": "media_player/browse_media", "entity_id": TV}
    if item is not None:
        message |= {name: item[name] for name in ("media_content_type", "media_content_id")}
    await client.send_json_auto_id(message)
    return await client.receive_json()


async def browse(client: Any, *path: str) -> dict[str, Any]:
    """Open one title after the other and return the last level."""
    level = (await ask(client))["result"]
    for title in path:
        item = next(child for child in level["children"] if child["title"] == title)
        assert item["can_expand"]
        answer = await ask(client, item)
        assert answer["success"], answer
        level = answer["result"]
    return level


def titles(level: dict[str, Any]) -> list[str]:
    return [child["title"] for child in level["children"]]


async def test_from_the_root_to_an_episode(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any
) -> None:
    films = silo.add_library("Films", library_id="1")
    shows = silo.add_library("Shows", kind="series", library_id="2")
    silo.add_library("Books", kind="ebooks", library_id="3")
    silo.add_item("Tides", library=films, content_id="movie-2")
    silo.add_item("Heat", library=films, content_id="movie-1")
    series = silo.add_item("Harbor Lights", kind="series", library=shows, content_id="series-1")
    silo.add_season(series, 0, [{"title": "Making of"}])
    silo.add_season(
        series, 1, [{"title": "Pilot", "content_id": "episode-1"}, {"content_id": "episode-2"}]
    )
    silo.add_home_section(
        "Go on",
        [
            {
                "content_id": "episode-1",
                "type": "episode",
                "title": "Pilot",
                "series_id": "series-1",
                "series_title": "Harbor Lights",
                "season_number": 1,
                "episode_number": 1,
            }
        ],
    )
    await paired(hass, silo)
    client = await hass_ws_client(hass)

    root = await browse(client)
    assert root["title"] == "Silo"
    assert titles(root) == ["Continue watching", "Recently added", "Films", "Shows"]
    assert not any(child["can_play"] for child in root["children"])

    assert titles(await browse(client, "Continue watching")) == ["Harbor Lights S01E01 - Pilot"]
    assert set(titles(await browse(client, "Recently added"))) == {
        "Heat",
        "Tides",
        "Harbor Lights",
    }
    movies = await browse(client, "Films")
    assert titles(movies) == ["Heat", "Tides"]
    assert movies["children"][0] | {"thumbnail": None} == {
        "title": "Heat",
        "media_class": "movie",
        "media_content_type": "movie",
        "media_content_id": "movie-1",
        "children_media_class": None,
        "can_play": True,
        "can_expand": False,
        "can_search": False,
        "thumbnail": None,
    } | {key: value for key, value in movies["children"][0].items() if "search_media" in key}
    shows_level = await browse(client, "Shows")
    assert [(row["can_play"], row["can_expand"]) for row in shows_level["children"]] == [
        (True, True)
    ]
    seasons = await browse(client, "Shows", "Harbor Lights")
    assert titles(seasons) == ["Specials", "Season 1"]
    assert seasons["can_play"]
    assert not any(child["can_play"] for child in seasons["children"])
    episodes = await browse(client, "Shows", "Harbor Lights", "Season 1")
    assert titles(episodes) == ["1. Pilot", "2. Episode 2"]
    assert [row["media_content_id"] for row in episodes["children"]] == ["episode-1", "episode-2"]
    assert all(row["can_play"] and not row["can_expand"] for row in episodes["children"])


async def test_a_long_list_goes_on(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any
) -> None:
    """In pages of 50, and each says how many are missing."""
    films = silo.add_library("Films", library_id="1")
    for number in range(120):
        silo.add_item(f"Film {number:03d}", library=films)
    await paired(hass, silo)
    client = await hass_ws_client(hass)

    first = await browse(client, "Films")
    assert titles(first) == [*(f"Film {number:03d}" for number in range(50)), "More"]
    assert first["not_shown"] == 70
    second = await browse(client, "Films", "More")
    assert second["title"] == "Films"
    assert second["not_shown"] == 20
    last = await browse(client, "Films", "More", "More")
    assert titles(last) == [f"Film {number:03d}" for number in range(100, 120)]
    assert last["not_shown"] == 0


async def test_pictures_come_through_home_assistant(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any, hass_client: Any
) -> None:
    """No link of Silo's reaches the browser. A picture that is gone is none."""
    films = silo.add_library("Films", library_id="1")
    link = silo.add_artwork("heat/poster", b"one")
    silo.add_item("Heat", library=films, content_id="movie-1", poster_url=link)
    await paired(hass, silo)
    level = await browse(await hass_ws_client(hass), "Films")
    address = level["children"][0]["thumbnail"]
    assert address.startswith(f"/api/media_player_proxy/{TV}/browse_media/")
    assert "sig=" not in str(level)
    assert silo.url not in str(level)

    browser = await hass_client()
    response = await browser.get(address)
    assert response.status == 200
    assert await response.read() == b"one"
    path, _, query = address.partition("media_image_id=")
    assert query
    for bad in ("", "poster-300-xyz", "poster-301-0123456789ab", "poster", "a.b-300-0123456789ab"):
        assert (await browser.get(f"{path}media_image_id={bad}")).status == 404
    # Home Assistant refuses a path that climbs before the player is asked.
    assert (await browser.get(f"{path}media_image_id=../a-300-0123456789ab")).status == 400


async def test_the_frame_of_an_unseen_episode_is_not_shown(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any
) -> None:
    shows = silo.add_library("Shows", kind="series", library_id="2")
    series = silo.add_item("Harbor Lights", kind="series", library=shows, content_id="series-1")
    still = {"still_url": silo.add_artwork("one/still"), "still_is_episode_still": True}
    silo.add_season(
        series,
        1,
        [{"title": "Seen", "user_data": {"played": True}, **still}, {"title": "Unseen", **still}],
    )
    await paired(hass, silo)
    level = await browse(await hass_ws_client(hass), "Shows", "Harbor Lights", "Season 1")
    seen, unseen = level["children"]
    assert "backdrop-500-" in seen["thumbnail"]
    assert unseen["thumbnail"] is None


async def test_the_library_is_that_of_who_watched_last(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any
) -> None:
    """When the key can read it and the options release it."""
    owner = silo.profiles[silo.owner["id"]][0]
    ben = silo.add_profile("Ben")
    entry = await paired(hass, silo, ben, profile_id=owner["id"])
    client = await hass_ws_client(hass)

    async def reader() -> str | None:
        silo.clear_requests()
        await browse(client)
        return silo.requests_to("/user/libraries")[-1].profile_id

    assert await reader() == ben["id"]

    # Somebody of another account: their library is out of the key's reach.
    silo.sessions.clear()
    guest = silo.add_user("guest")
    silo.add_session(device_id="tv-1", user=guest, profile=silo.add_profile("Guest", user=guest))
    await poll(hass, entry)
    assert await reader() == owner["id"]


@pytest.mark.parametrize("has_pin", [True, False])
async def test_a_profile_that_is_not_released(
    hass: HomeAssistant,
    silo: FakeSilo,
    hass_ws_client: Any,
    has_pin: bool,
) -> None:
    """Nothing is read as it, and the error says what an administrator can do."""
    options = {} if has_pin else choice(silo.owner)
    silo.profiles[silo.owner["id"]][0]["has_pin"] = has_pin
    silo.add_library("Films", library_id="1")
    await paired(hass, silo, **options)
    client = await hass_ws_client(hass)
    # The title on the TV is read for its end credits, which nobody sees.
    await settle(hass)
    silo.clear_requests()
    for item in (
        None,
        {"media_content_type": "continue_watching", "media_content_id": "all"},
        {"media_content_type": "recently_added", "media_content_id": "all"},
        {"media_content_type": "library", "media_content_id": "1"},
        {"media_content_type": "series", "media_content_id": "series-1"},
    ):
        answer = await ask(client, item)
        assert not answer["success"]
        assert "Profiles for the dashboard" in answer["error"]["message"]
    assert not silo.requests_to("/user/libraries")
    assert not silo.requests_to("/catalog*")


@pytest.mark.parametrize("released", ["Marta", "Ben"])
async def test_only_the_released_one_of_two_profiles_is_shown(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any, released: str
) -> None:
    """Ben watched last and Silomatic works as Marta. Either takes the other's place."""
    owner = silo.profiles[silo.owner["id"]][0]
    ben = silo.add_profile("Ben")
    chosen = {"Marta": owner["id"], "Ben": ben["id"]}[released]
    await paired(hass, silo, ben, profile_id=owner["id"], **choice(silo.owner, chosen))
    client = await hass_ws_client(hass)
    silo.clear_requests()

    root = await browse(client)

    assert titles(root) == ["Continue watching", "Recently added"]
    assert {sent.profile_id for sent in silo.requests_to("/user/libraries")} == {chosen}


async def test_a_pin_that_is_set_later_closes_the_library(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any, hass_client: Any, clock: Clock
) -> None:
    """With its pictures, whose addresses are known by then."""
    films = silo.add_library("Films", library_id="1")
    link = silo.add_artwork("heat/poster", b"one")
    silo.add_item("Heat", library=films, content_id="movie-1", poster_url=link)
    await paired(hass, silo)
    client, browser = await hass_ws_client(hass), await hass_client()
    address = (await browse(client, "Films"))["children"][0]["thumbnail"]
    assert (await browser.get(address)).status == 200

    silo.profiles[silo.owner["id"]][0]["has_pin"] = True
    clock.move(3600)

    assert (await browser.get(address)).status == 404
    answer = await ask(client)
    assert not answer["success"]
    assert "Profiles for the dashboard" in answer["error"]["message"]


async def test_a_title_whose_id_no_tv_can_be_sent(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any
) -> None:
    """It is listed, but does not offer what would fail."""
    films = silo.add_library("Films", library_id="1")
    silo.add_item("Heat", library=films, content_id="movie-1")
    silo.add_item("Tides", library=films, content_id="movie~2")
    await paired(hass, silo)

    level = await browse(await hass_ws_client(hass), "Films")

    assert [(row["title"], row["can_play"]) for row in level["children"]] == [
        ("Heat", True),
        ("Tides", False),
    ]


@pytest.mark.parametrize(
    ("media_type", "media_id"),
    [
        ("library", "9"),
        ("library", "../1"),
        ("library", "1/50"),
        ("library", "1/50/made-up"),
        ("library", "1/x/y"),
        ("recently_added", "1"),
        ("series", "movie-1"),
        ("series", "nothing"),
        ("season", "series-1"),
        ("season", "series-1/x"),
        ("season", "series-1/99"),
        ("movie", "movie-1"),
        ("url", "https://example.org"),
    ],
)
async def test_levels_that_do_not_exist(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any, media_type: str, media_id: str
) -> None:
    films = silo.add_library("Films", library_id="1")
    silo.add_item("Heat", library=films, content_id="movie-1")
    silo.add_item("Lights", kind="series", content_id="series-1")
    await paired(hass, silo)
    answer = await ask(
        await hass_ws_client(hass),
        {"media_content_type": media_type, "media_content_id": media_id},
    )
    assert not answer["success"]
    assert "Silo does not have this" in answer["error"]["message"]


async def test_a_server_that_does_not_answer(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any
) -> None:
    await paired(hass, silo)
    client = await hass_ws_client(hass)
    silo.fail("/user/libraries", 503)
    answer = await ask(client)
    assert not answer["success"]
    assert "Silo could not list the library" in answer["error"]["message"]


async def test_a_server_that_is_gone_is_not_named(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any
) -> None:
    """Every user reads this error, so it holds neither host nor port."""
    await paired(hass, silo)
    client = await hass_ws_client(hass)
    port = silo.url.rpartition(":")[2]
    await silo.close()

    answer = await ask(client)

    assert not answer["success"]
    message = answer["error"]["message"]
    assert "Silo could not list the library: GET /user/libraries failed" in message
    assert "127.0.0.1" not in message
    assert port not in message
