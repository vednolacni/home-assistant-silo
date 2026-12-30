"""Which routes of Silo answer the library card, and how pages follow each other."""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest

from custom_components.ha_silo.api import SiloApiError, SiloNotFoundError, SiloUnavailableError
from custom_components.ha_silo.browse import (
    FEATURES_LIFE,
    FEATURES_RETRY,
    MAX_ROWS,
    PROFILES_LIFE,
    SORTS,
    Cursor,
    CursorError,
    ItemsRequest,
    catalog_params,
)
from custom_components.ha_silo.shelf import Shelf
from tests.core.library_samples import reader_for
from tests.fake_silo import FakeSilo

SHELF = Shelf(lambda content_id, art, size: f"/{content_id}/{art.kind}/{size}", "http://x")
WIDTHS = {"poster_width": "500", "backdrop_width": "1280", "still_width": "1280"}


class Clock:
    """Time a test moves."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def titles(answer: dict[str, Any]) -> list[str]:
    return [item["title"] for item in answer["items"]]


def paths(silo: FakeSilo) -> list[str]:
    """Paths asked for, without the questions about what the server can do."""
    return [row.path for row in silo.requests if not row.path.endswith("/capabilities")]


# -------------------------------------------------------------------- requests


@pytest.mark.parametrize(
    ("request_", "params"),
    [
        (ItemsRequest("recently_added"), {"type": "video", "sort": "-added_at"}),
        (
            ItemsRequest("recently_added", media_type="episode"),
            {"type": "episode", "sort": "-added_at"},
        ),
        (
            ItemsRequest("recently_added", library_id="2"),
            {"library_id": "2", "sort": "-added_at"},
        ),
        (ItemsRequest("favorites"), {"source": "favorites"}),
        (
            ItemsRequest("favorites", media_type="movie", library_id="1"),
            {"source": "favorites", "type": "movie", "library_id": "1"},
        ),
        (ItemsRequest("search", query="heat"), {"q": "heat", "type": "video"}),
        (
            ItemsRequest("search", query="heat", media_type="series"),
            {"q": "heat", "type": "series"},
        ),
        (ItemsRequest("library"), {"type": "video", "sort": "-added_at"}),
        (ItemsRequest("library", sort="title"), {"type": "video", "sort": "title"}),
        (
            ItemsRequest("library", sort="title", descending=True),
            {"type": "video", "sort": "-title"},
        ),
        (
            ItemsRequest("library", sort="rating", descending=False),
            {"type": "video", "sort": "rating_tmdb"},
        ),
        (ItemsRequest("library", sort="release"), {"type": "video", "sort": "-release_date"}),
        (ItemsRequest("library", sort="year"), {"type": "video", "sort": "-year"}),
        # A filter or an order means nothing elsewhere.
        (
            ItemsRequest("recently_added", watched="watched", sort="title"),
            {"type": "video", "sort": "-added_at"},
        ),
    ],
)
def test_the_query_of_a_source(request_: ItemsRequest, params: dict[str, Any]) -> None:
    """Every source but the Home rows is one read of the catalog."""
    assert catalog_params(request_) == params


@pytest.mark.parametrize(("word", "value"), [("watched", True), ("unwatched", False)])
def test_the_watched_filter_is_a_rule(word: str, value: bool) -> None:
    """Silo has no parameter of its own for it."""
    params = catalog_params(ItemsRequest("library", watched=word))
    rule = {"field": "watched", "op": "is", "value": value}
    assert json.loads(params["groups"]) == [{"match": "all", "rules": [rule]}]


def test_a_search_finds_episodes_where_the_server_can() -> None:
    """The type for that is refused by a server that does not have it."""
    request = ItemsRequest("search", query="heat")
    assert catalog_params(request, episodes_in_search=True)["type"] == "video_with_episodes"


# --------------------------------------------------------------------- cursors


@pytest.mark.parametrize("position", ["abc", 40])
def test_a_cursor_survives_the_trip(position: str | int) -> None:
    """Page size and picture size travel along."""
    cursor = Cursor(20, 500, position)
    assert Cursor.decode(cursor.encode("print"), "print") == cursor
    with pytest.raises(CursorError):
        Cursor.decode(cursor.encode("print"), "other")


@pytest.mark.parametrize(
    "values",
    [
        "text",
        ["print", 20, 500],
        ["print", 0, 500, "x"],
        ["print", 101, 500, "x"],
        ["print", True, 500, "x"],
        ["print", 20, 501, "x"],
        ["print", 20, 500, -1],
        ["print", 20, 500, True],
        ["print", 20, 500, ""],
        ["print", 20, 500, None],
    ],
)
def test_a_cursor_somebody_wrote_is_refused(values: Any) -> None:
    """It has been in a browser."""
    word = Cursor(20, 500, "x").encode("print")
    forged = base64.urlsafe_b64encode(json.dumps(values).encode()).decode().rstrip("=")
    assert Cursor.decode(word, "print").position == "x"
    with pytest.raises(CursorError):
        Cursor.decode(forged, "print")


@pytest.mark.parametrize("text", ["", "%", "ž", "AAAA", "a", "W1tb" * 1000])
def test_noise_is_not_a_cursor(text: str) -> None:
    """Whatever it is, it is refused in one way."""
    with pytest.raises(CursorError):
        Cursor.decode(text, "print")


@pytest.mark.parametrize("word", sorted(SORTS))
async def test_silo_takes_every_order_of_the_card(silo: FakeSilo, word: str) -> None:
    """Silo refuses a word it does not sort by. A real server refused "rating"."""
    silo.add_item("Low", rating_tmdb=5.1)
    silo.add_item("High", rating_tmdb=8.4)
    async with reader_for(silo, Clock()) as (reader, profile_id):
        answer = await reader.items(profile_id, ItemsRequest("library", sort=word), SHELF)
    assert sorted(titles(answer)) == ["High", "Low"]
    if word == "rating":
        assert titles(answer) == ["High", "Low"]


async def test_the_day_an_episode_airs_is_read_from_a_list(silo: FakeSilo) -> None:
    """A list calls it the release date, the details the air date."""
    episode = silo.add_item(
        "Low Water", kind="episode", series_title="Harbor", air_date="2026-05-01"
    )
    async with reader_for(silo, Clock()) as (reader, profile_id):
        listed = await reader.items(
            profile_id, ItemsRequest("recently_added", media_type="episode"), SHELF
        )
        detail = await reader.item(profile_id, episode["content_id"], SHELF)
    assert [item["air_date"] for item in listed["items"]] == ["2026-05-01"]
    assert detail["item"]["air_date"] == "2026-05-01"


async def test_paging_through_the_catalog(silo: FakeSilo) -> None:
    """A page that follows repeats what Silo's cursor is tied to."""
    for number in range(5):
        silo.add_item(f"Film {number}")
    async with reader_for(silo, Clock()) as (reader, profile_id):
        first = await reader.items(
            profile_id, ItemsRequest("library", sort="title", limit=2), SHELF
        )
        assert titles(first) == ["Film 0", "Film 1"]
        assert (first["total"], first["total_exact"]) == (5, True)

        # The card has been resized since and asks for something else.
        wide = Shelf(SHELF.picture, SHELF.base_url, 1000)
        request = ItemsRequest("library", sort="title", limit=50, cursor=first["next_cursor"])
        second = await reader.items(profile_id, request, wide)
        assert titles(second) == ["Film 2", "Film 3"]
        query = silo.requests_to("/catalog")[-1].query
        assert (query["limit"], query["poster_width"]) == ("2", "500")

        request = ItemsRequest("library", sort="title", cursor=second["next_cursor"])
        last = await reader.items(profile_id, request, SHELF)
        assert titles(last) == ["Film 4"]
        assert last["next_cursor"] is None

        for other in (
            ItemsRequest("library", sort="year", cursor=first["next_cursor"]),
            ItemsRequest("favorites", cursor=first["next_cursor"]),
            ItemsRequest("continue_watching", cursor=first["next_cursor"]),
        ):
            with pytest.raises(CursorError):
                await reader.items(profile_id, other, SHELF)
        with pytest.raises(CursorError):
            await reader.items("another-profile", request, SHELF)


# --------------------------------------------------------------------- sources


async def test_one_request_answers_a_list(silo: FakeSilo) -> None:
    """However long it is. What the server can do is asked once an hour."""
    for number in range(60):
        silo.add_item(f"Film {number}")
    clock = Clock()
    async with reader_for(silo, clock) as (reader, profile_id):
        request = ItemsRequest("recently_added", limit=50)
        answer = await reader.items(profile_id, request, SHELF)
        assert titles(answer)[:2] == ["Film 59", "Film 58"]
        assert len(silo.requests) == 3
        query = silo.requests_to("/catalog")[-1].query
        assert query == {"type": "video", "sort": "-added_at", "limit": "50", **WIDTHS}
        assert silo.requests[-1].profile_id == profile_id

        await reader.items(profile_id, request, SHELF)
        assert len(silo.requests) == 4
        clock.now += FEATURES_LIFE
        await reader.items(profile_id, request, SHELF)
        assert len(silo.requests) == 7


async def test_an_older_server_is_asked_for_no_sizes(silo: FakeSilo) -> None:
    """It would refuse the whole read for a parameter it does not know."""
    silo.add_item("Heat")
    silo.fail("/images/capabilities", 404)
    clock = Clock()
    async with reader_for(silo, clock) as (reader, profile_id):
        request = ItemsRequest("search", query="heat")
        assert titles(await reader.items(profile_id, request, SHELF)) == ["Heat"]
        assert silo.requests_to("/catalog")[-1].query == {
            "q": "heat",
            "type": "video",
            "limit": "20",
        }
        silo.clear_faults()
        clock.now += FEATURES_RETRY
        await reader.items(profile_id, request, SHELF)
        assert silo.requests_to("/catalog")[-1].query["poster_width"] == "500"


async def test_a_parameter_name_from_the_server_is_not_trusted(silo: FakeSilo) -> None:
    """Only the names that are known are used."""
    silo.image_features["slot_width_params"] = {"poster": "library_id", "backdrop": 5}
    async with reader_for(silo, Clock()) as (reader, profile_id):
        await reader.items(profile_id, ItemsRequest("favorites"), SHELF)
        assert silo.requests_to("/catalog")[-1].query == {"source": "favorites", "limit": "20"}


async def test_favorites_and_filters(silo: FakeSilo) -> None:
    """As the profile marked them."""
    heat, ronin = silo.add_item("Heat"), silo.add_item("Ronin")
    async with reader_for(silo, Clock()) as (reader, profile_id):
        silo.favorites.add((silo.owner["id"], profile_id, heat["content_id"]))
        silo.watched.add((silo.owner["id"], profile_id, ronin["content_id"]))
        answer = await reader.items(profile_id, ItemsRequest("favorites"), SHELF)
        assert titles(answer) == ["Heat"]
        assert answer["items"][0]["favorite"] is True
        for word, title in (("watched", "Ronin"), ("unwatched", "Heat")):
            request = ItemsRequest("library", watched=word)
            assert titles(await reader.items(profile_id, request, SHELF)) == [title]


def home(silo: FakeSilo, *, separate: bool = False) -> None:
    """Fill the Home rows as a server does by default, or keep the two apart."""
    started = silo.add_item("Heat", item_source="in_progress", position_seconds=9, runtime=10)
    proposed = silo.add_item("Pilot", kind="episode", item_source="next_up")
    silo.add_home_section("Neues", [silo.add_item("New")], section_type="recently_added")
    if separate:
        silo.add_home_section("Weiter", [started])
        silo.add_home_section("Gleich", [proposed], section_type="next_up")
    else:
        silo.add_home_section("Weiter", [started, proposed])


async def test_continue_watching_and_next_up_share_a_row(silo: FakeSilo) -> None:
    """The row is found by its type, whatever it is called."""
    home(silo)
    async with reader_for(silo, Clock()) as (reader, profile_id):
        answer = await reader.items(profile_id, ItemsRequest("continue_watching"), SHELF)
        assert [(item["title"], item["next_up"]) for item in answer["items"]] == [
            ("Heat", False),
            ("Pilot", True),
        ]
        assert (answer["total"], answer["next_cursor"]) == (2, None)
        assert len(paths(silo)) == 2
        answer = await reader.items(profile_id, ItemsRequest("next_up"), SHELF)
        assert titles(answer) == ["Pilot"]
        request = ItemsRequest("continue_watching", media_type="movie")
        assert titles(await reader.items(profile_id, request, SHELF)) == ["Heat"]


async def test_next_up_has_a_row_of_its_own_on_some_servers(silo: FakeSilo) -> None:
    """Then it is that row."""
    home(silo, separate=True)
    async with reader_for(silo, Clock()) as (reader, profile_id):
        answer = await reader.items(profile_id, ItemsRequest("next_up"), SHELF)
        assert [(item["title"], item["next_up"]) for item in answer["items"]] == [("Pilot", True)]
        answer = await reader.items(profile_id, ItemsRequest("continue_watching"), SHELF)
        assert titles(answer) == ["Heat"]


async def test_no_such_row_is_an_empty_list(silo: FakeSilo) -> None:
    """An administrator may have removed it."""
    async with reader_for(silo, Clock()) as (reader, profile_id):
        answer = await reader.items(profile_id, ItemsRequest("continue_watching"), SHELF)
        assert answer == {"items": [], "next_cursor": None, "total": 0, "total_exact": True}


async def test_the_rows_of_one_library(silo: FakeSilo) -> None:
    """They come from the library's own page."""
    home(silo)
    card = silo.add_item("Ronin", item_source="in_progress")
    silo.library_pages["2"] = [
        {"id": "cw", "section_type": "continue_watching", "title": "x", "items": [card]}
    ]
    async with reader_for(silo, Clock()) as (reader, profile_id):
        request = ItemsRequest("continue_watching", library_id="2")
        assert titles(await reader.items(profile_id, request, SHELF)) == ["Ronin"]
        assert paths(silo) == ["/library/2/layout", "/library/2/sections/cw/items"]


async def test_trending_is_a_row_of_the_home_page(silo: FakeSilo) -> None:
    """In the order of the ranking, and with nothing about episodes that follow."""
    home(silo)
    cards = [silo.add_item("Second"), silo.add_item("First", kind="series"), silo.add_item("Third")]
    silo.add_home_section("Angesagt", cards, section_type="trending_discover")
    async with reader_for(silo, Clock()) as (reader, profile_id):
        answer = await reader.items(profile_id, ItemsRequest("trending"), SHELF)
        assert titles(answer) == ["Second", "First", "Third"]
        assert (answer["total"], answer["total_exact"]) == (3, True)
        assert all("next_up" not in item for item in answer["items"])
        assert len(paths(silo)) == 2

        page = await reader.items(profile_id, ItemsRequest("trending", limit=2), SHELF)
        request = ItemsRequest("trending", limit=2, cursor=page["next_cursor"])
        assert titles(await reader.items(profile_id, request, SHELF)) == ["Third"]
        for kind, expected in (("series", ["First"]), ("movie", ["Second", "Third"])):
            request = ItemsRequest("trending", media_type=kind)
            assert titles(await reader.items(profile_id, request, SHELF)) == expected


async def test_what_the_world_watches_goes_before_the_server(silo: FakeSilo) -> None:
    """Whichever is higher on the page. What is popular on the server may be a book."""
    book = silo.add_item("Read Aloud", kind="audiobook")
    own = [book, silo.add_item("Watched Here")]
    silo.add_home_section("x", own, section_type="trending_on_server")
    world = silo.add_home_section("y", [silo.add_item("Hit")], section_type="trending_discover")
    async with reader_for(silo, Clock()) as (reader, profile_id):
        assert titles(await reader.items(profile_id, ItemsRequest("trending"), SHELF)) == ["Hit"]
        # Nothing the world watches is on the server, or the row was removed.
        world["items"] = []
        answer = await reader.items(profile_id, ItemsRequest("trending"), SHELF)
        assert (titles(answer), answer["total"]) == (["Watched Here"], 1)
        silo.home.remove(world)
        answer = await reader.items(profile_id, ItemsRequest("trending"), SHELF)
        assert titles(answer) == ["Watched Here"]


async def test_a_row_for_movies_and_one_for_series(silo: FakeSilo) -> None:
    """An administrator can split the trending titles. A card finds its half."""
    movies, series = [silo.add_item("Film")], [silo.add_item("Show", kind="series")]
    silo.add_home_section("Films", movies, section_type="trending_discover")
    silo.add_home_section("Shows", series, section_type="trending_discover")
    async with reader_for(silo, Clock()) as (reader, profile_id):
        for kind, expected in (("movie", ["Film"]), ("series", ["Show"]), (None, ["Film"])):
            request = ItemsRequest("trending", media_type=kind)
            assert titles(await reader.items(profile_id, request, SHELF)) == expected


async def test_only_so_many_rows_are_read(silo: FakeSilo) -> None:
    """A page may be full of rows with nothing in them, and each costs a request."""
    rows = [silo.add_home_section("x", section_type="trending_discover") for _ in range(6)]
    async with reader_for(silo, Clock()) as (reader, profile_id):
        rows[MAX_ROWS]["items"] = [silo.add_item("Too Far Down")]
        answer = await reader.items(profile_id, ItemsRequest("trending"), SHELF)
        assert answer["items"] == []
        assert len(paths(silo)) == 1 + MAX_ROWS == 5
        rows[MAX_ROWS - 1]["items"] = [silo.add_item("Just In Time")]
        answer = await reader.items(profile_id, ItemsRequest("trending"), SHELF)
        assert titles(answer) == ["Just In Time"]


async def test_only_the_first_row_of_what_was_started(silo: FakeSilo) -> None:
    """What somebody listens to has a row of the same type."""
    silo.add_home_section("Continue Watching", [])
    silo.add_home_section("Continue Listening", [silo.add_item("Read Aloud", kind="audiobook")])
    async with reader_for(silo, Clock()) as (reader, profile_id):
        answer = await reader.items(profile_id, ItemsRequest("continue_watching"), SHELF)
        assert answer["items"] == []


async def test_a_library_without_a_trending_row(silo: FakeSilo) -> None:
    """Silo has the row on the home page only, until an administrator adds it."""
    silo.add_home_section("x", [silo.add_item("Hit")], section_type="trending_discover")
    async with reader_for(silo, Clock()) as (reader, profile_id):
        request = ItemsRequest("trending", library_id="2")
        answer = await reader.items(profile_id, request, SHELF)
        assert answer == {"items": [], "next_cursor": None, "total": 0, "total_exact": True}
        assert paths(silo) == ["/library/2/layout"]

        row = {"id": "tr", "section_type": "trending_discover", "title": "x"}
        silo.library_pages["2"] = [{**row, "items": [silo.add_item("Hit of the library")]}]
        assert titles(await reader.items(profile_id, request, SHELF)) == ["Hit of the library"]


async def test_paging_through_a_home_row(silo: FakeSilo) -> None:
    """Silo gives the row as a whole, so the pages are cut here."""
    silo.add_home_section("x", [silo.add_item(f"Film {number}") for number in range(5)])
    async with reader_for(silo, Clock()) as (reader, profile_id):
        seen, cursor = [], None
        for _ in range(3):
            request = ItemsRequest("continue_watching", limit=2, cursor=cursor)
            answer = await reader.items(profile_id, request, SHELF)
            seen += titles(answer)
            cursor = answer["next_cursor"]
        assert seen == [f"Film {number}" for number in range(5)]
        assert cursor is None

        # A last page that is full has nothing behind it either.
        request = ItemsRequest("continue_watching", limit=5)
        answer = await reader.items(profile_id, request, SHELF)
        assert (len(answer["items"]), answer["next_cursor"]) == (5, None)

        # The place in one list says nothing about another.
        request = ItemsRequest("continue_watching", limit=2, media_type="movie")
        cursor = (await reader.items(profile_id, request, SHELF))["next_cursor"]
        assert cursor is not None
        for other in (None, "series"):
            request = ItemsRequest("continue_watching", limit=2, media_type=other, cursor=cursor)
            with pytest.raises(CursorError):
                await reader.items(profile_id, request, SHELF)


# --------------------------------------------------------------------- details


async def test_details_of_a_series_bring_its_seasons(silo: FakeSilo) -> None:
    """Two requests, and one for a movie."""
    series = silo.add_item("Show", kind="series")
    silo.add_season(series, 1, [{}, {}], user_data={"watched_count": 1})
    movie = silo.add_item("Heat")
    async with reader_for(silo, Clock()) as (reader, profile_id):
        answer = await reader.item(profile_id, series["content_id"], SHELF)
        assert answer["seasons"] == [
            {"season_number": 1, "title": "Season 1", "episode_count": 2, "watched_count": 1}
        ]
        assert len(paths(silo)) == 2
        assert "seasons" not in await reader.item(profile_id, movie["content_id"], SHELF)
        assert len(paths(silo)) == 3
        episodes = await reader.episodes(profile_id, series["content_id"], 1, SHELF)
        assert [item["episode_number"] for item in episodes] == [1, 2]
        with pytest.raises(SiloNotFoundError):
            await reader.item(profile_id, "gone", SHELF)


async def test_an_answer_nobody_expects_is_an_empty_list(silo: FakeSilo) -> None:
    """A proxy or a newer server may send anything."""
    async with reader_for(silo, Clock()) as (reader, profile_id):
        silo.respond("/catalog", {"items": {"a": 1}, "page": [], "total": "many"})
        answer = await reader.items(profile_id, ItemsRequest("library"), SHELF)
        assert answer == {"items": [], "next_cursor": None, "total": None, "total_exact": False}


async def test_a_cursor_silo_no_longer_knows(silo: FakeSilo) -> None:
    """Its refusal reaches the caller, who tells it from other failures."""
    silo.add_item("Heat")
    async with reader_for(silo, Clock()) as (reader, profile_id):
        request = ItemsRequest("library")
        cursor = Cursor(20, 500, "stale!").encode(request.fingerprint(profile_id))
        with pytest.raises(SiloApiError) as raised:
            await reader.items(profile_id, ItemsRequest("library", cursor=cursor), SHELF)
        assert raised.value.status in (400, 422)
        silo.fail("/catalog", 503)
        with pytest.raises(SiloUnavailableError):
            await reader.items(profile_id, request, SHELF)


# -------------------------------------------------------------------- profiles


async def test_profiles_are_read_again_now_and_then(silo: FakeSilo) -> None:
    """So that a PIN set in Silo is noticed, at the cost of a request now and then."""
    clock = Clock()
    async with reader_for(silo, clock) as (reader, _):
        assert await reader.latest_profiles() is None
        assert silo.requests == []
        silo.profiles[silo.owner["id"]][0]["has_pin"] = True
        clock.now += PROFILES_LIFE
        latest = await reader.latest_profiles()
        assert latest is not None
        assert latest[0]["has_pin"] is True
        await reader.latest_profiles()
        assert len(silo.requests) == 1

        silo.fail("/profiles", 503)
        clock.now += PROFILES_LIFE
        assert await reader.latest_profiles() == latest


async def test_the_released_profiles_follow_the_latest_reading(silo: FakeSilo) -> None:
    """One question for all who show a library. A form may ask the server at once."""
    clock = Clock()
    async with reader_for(silo, clock) as (reader, profile_id):
        known = {"account": silo.owner["id"], "with_pin": []}
        options = {"dashboard_profiles": [profile_id], "dashboard_profiles_known": known}
        assert await reader.released({}) == await reader.released(options) == {profile_id}
        assert silo.requests == []

        silo.profiles[silo.owner["id"]][0]["has_pin"] = True
        await reader.latest_profiles(fresh=True)
        assert await reader.released({}) == await reader.released(options) == set()
        known["with_pin"] = [profile_id]
        assert await reader.released(options) == {profile_id}
        assert len(silo.requests) == 1

        silo.fail("/profiles", 503)
        assert await reader.latest_profiles(fresh=True)
        assert await reader.released({}) == set()
        assert len(silo.requests) == 2
