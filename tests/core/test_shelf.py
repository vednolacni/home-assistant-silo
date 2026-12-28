"""What the library card is told about a title, whatever Silo says about it."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.silomatic.catalog import OVERVIEW_LIMIT
from custom_components.silomatic.shelf import (
    CAST_LIMIT,
    Art,
    Shelf,
    choice_record,
    choose_art,
    find_art,
    is_id,
    open_url,
    poster_size,
    protected_profiles,
    released_profiles,
    shape_detail,
    shape_episode,
    shape_item,
    shape_items,
    shape_library,
    shape_season,
    trailer_url,
    web_address,
)

BASE = "http://silo.local:8070"
LINK = "/api/v2/artwork/a/poster?exp=1&sig=2"


def shelf(**options: Any) -> Shelf:
    """A shelf whose picture addresses tell what was chosen."""
    return Shelf(
        lambda content_id, art, size: f"/pic/{content_id}/{art.kind}/{size}/{art.link}",
        BASE,
        **options,
    )


def shape(**row: Any) -> dict[str, Any]:
    return shape_item({"content_id": "movie-1", **row}, shelf())


# ----------------------------------------------------------------------- items


def test_a_title_that_says_nothing_is_only_its_id() -> None:
    """Unknown is absent."""
    assert shape() == {"content_id": "movie-1", "open_url": f"{BASE}/item/movie-1"}


@pytest.mark.parametrize("content_id", [None, "", 12, [], {"id": 1}])
def test_a_title_without_an_id_is_left_out(content_id: Any) -> None:
    """There is nothing to ask for more by."""
    rows = [{"content_id": content_id, "title": "x"}, {"content_id": "movie-2"}]
    assert [item["content_id"] for item in shape_items(rows, shelf())] == ["movie-2"]


@pytest.mark.parametrize("wrong", [None, "", [], {}, [1], {"a": 1}, True, float("nan"), -1])
def test_values_of_a_wrong_type_are_left_out(wrong: Any) -> None:
    """One odd field costs that field and nothing else."""
    names = (
        "title year series_id series_title season_number episode_number episode_labels air_date "
        "added_at runtime genres content_rating rating_tmdb rating_imdb overview user_state "
        "user_data overlay_summary poster_url backdrop_url position_seconds duration_seconds"
    )
    item = shape(type="movie", **dict.fromkeys(names.split(), wrong))
    assert item == {
        "content_id": "movie-1",
        "media_type": "movie",
        "open_url": f"{BASE}/item/movie-1",
    }


def test_text_that_looks_like_markup_is_passed_on_unchanged() -> None:
    """The card writes it as text; escaping here would show up there."""
    title = '<img src=x onerror=alert(1)> & "quotes" ${x}'
    assert shape(title=title, overview=title)["title"] == title
    assert shape(overview=title)["overview"] == title


def test_a_long_overview_is_cut_in_lists_only() -> None:
    """A page of titles stays small."""
    row = {"content_id": "movie-1", "overview": "word " * 4000}
    short = shape_item(row, shelf())["overview"]
    assert len(short) <= OVERVIEW_LIMIT
    assert short.endswith("…")
    assert shape_detail(row, shelf())["overview"] == row["overview"]


def test_an_unknown_kind_of_title_keeps_its_name() -> None:
    """A newer server may have more kinds than this code knows."""
    item = shape(type="hologram", title="X", poster_url=LINK)
    assert item["media_type"] == "hologram"
    assert item["images"] == {"poster": f"/pic/movie-1/poster/500/{LINK}"}


def test_season_zero_is_a_number() -> None:
    """Specials are season 0; a year or a rating of 0 is an unknown one."""
    item = shape(type="episode", season_number=0, episode_number=2, year=0, rating_tmdb=0.0)
    assert (item["season_number"], item["episode_number"]) == (0, 2)
    assert not {"year", "rating_tmdb"} & item.keys()


def test_the_state_of_the_profile() -> None:
    """Watched and favorite are told when Silo says so, also when they are false."""
    state = {"played": False, "is_favorite": True}
    item = shape(type="movie", user_state=state)
    assert (item["watched"], item["favorite"]) == (False, True)
    assert not {"watched", "favorite"} & shape(type="movie").keys()


@pytest.mark.parametrize(
    ("row", "progress"),
    [
        ({"position_seconds": 60, "duration_seconds": 600}, {"position": 60, "duration": 600}),
        (
            {"user_data": {"position_seconds": 60, "duration_seconds": 600}},
            {"position": 60, "duration": 600},
        ),
        ({"position_seconds": 60, "runtime": 10}, {"position": 60, "duration": 600}),
        ({"position_seconds": 60}, None),
        ({"position_seconds": 0, "duration_seconds": 600}, None),
        (
            {"position_seconds": 60, "duration_seconds": 600, "user_state": {"played": True}},
            None,
        ),
        ({"type": "series", "position_seconds": 60, "duration_seconds": 600}, None),
    ],
)
def test_progress_of_a_started_title(row: dict[str, Any], progress: Any) -> None:
    """Only what was started and not finished has some, and only with a length."""
    assert shape(**{"type": "movie", **row}).get("progress") == progress


@pytest.mark.parametrize(
    "row",
    [
        # In a row of Home, and in the details or the list of a season.
        {
            "item_source": "in_progress",
            "position_seconds": 60,
            "duration_seconds": 600,
            "user_state": {"played": True},
        },
        {
            "user_state": {"played": True},
            "user_data": {
                "played": True,
                "is_in_progress": True,
                "position_seconds": 60,
                "duration_seconds": 600,
            },
        },
    ],
)
def test_a_title_that_is_watched_again_is_both(row: dict[str, Any]) -> None:
    """Silo keeps it as watched, and says where the profile is now."""
    item = shape(type="movie", **row)
    assert item["watched"] is True
    assert item["progress"] == {"position": 60, "duration": 600}


def test_unwatched_episodes_of_a_series() -> None:
    """From the state of a card, or the rollup of a detail. Zero is a number."""
    counted = {"unplayed_count": 0}
    assert shape(type="series", user_state=counted)["unwatched_count"] == 0
    assert shape(type="series", user_data={"unplayed_count": 4})["unwatched_count"] == 4
    assert "unwatched_count" not in shape(type="movie", user_state=counted)


def test_quality_holds_texts_only() -> None:
    """The words of the overlay summary, without the ones that say nothing."""
    summary = {"resolution": "4K", "hdr": "", "audio": 5, "audio_channels": "7.1", "container": "x"}
    assert shape(overlay_summary=summary)["quality"] == {
        "resolution": "4K",
        "audio_channels": "7.1",
    }


# -------------------------------------------------------------------- pictures


def test_an_id_that_cannot_be_part_of_a_path_gets_no_picture() -> None:
    """The title itself is still shown."""
    item = shape_item({"content_id": "a/../b", "poster_url": LINK}, shelf())
    assert "images" not in item
    assert item["open_url"] == f"{BASE}/item/a%2F..%2Fb"


@pytest.mark.parametrize(
    ("value", "fine"),
    [
        ("movie-tmdb-949", True),
        ("8712349871234", True),
        ("mv_123", True),
        ("a" * 200, True),
        ("a" * 201, False),
        ("", False),
        (".", False),
        ("..", False),
        ("a/b", False),
        ("a?b", False),
        ("a%2Fb", False),
        ("a\n", False),
        ("ž", False),
        (5, False),
    ],
)
def test_ids(value: Any, fine: bool) -> None:
    """Letters, digits and four marks, and never a step up a path."""
    assert is_id(value) is fine


def episode(**row: Any) -> dict[str, Any]:
    return {"content_id": "episode-1", "type": "episode", **row}


def test_a_still_is_never_a_poster() -> None:
    """The season's poster stands in, and the still becomes the backdrop."""
    row = episode(
        poster_url="/still",
        poster_is_episode_still=True,
        season_poster_url="/season",
        series_poster_url="/series",
    )
    arts = choose_art(row)
    assert (arts["poster"].link, arts["backdrop"].link) == ("/season", "/still")
    assert arts["backdrop"].is_still is True
    assert shape_item(row, shelf())["spoiler"] is True


@pytest.mark.parametrize("shape_row", ["list", "detail", "season"])
@pytest.mark.parametrize("known", [True, False, None])
@pytest.mark.parametrize("stand_in", [None, "season", "series"])
def test_the_poster_of_an_episode_is_never_a_frame(
    shape_row: str, known: bool | None, stand_in: str | None
) -> None:
    """A promise the card builds on, in each of the three answers with episodes."""
    row: dict[str, Any] = {"content_id": "episode-1", "poster_url": "/own"}
    if known is not None:
        row["poster_is_episode_still"] = known
    if stand_in is not None:
        row[f"{stand_in}_poster_url"] = f"/{stand_in}"
    if shape_row == "season":
        # Silo leaves the type out in such a list.
        item = shape_episode(row, "series-1", shelf())
    else:
        item = {"list": shape_item, "detail": shape_detail}[shape_row](
            {**row, "type": "episode"}, shelf()
        )
    link = "/own" if known is False else stand_in and f"/{stand_in}"
    images = item.get("images", {})
    assert images.get("poster") == (link and f"/pic/episode-1/poster/500/{link}")
    # What is known to be a frame is the backdrop, and marked.
    assert ("backdrop" in images) is (known is True)
    assert item.get("spoiler", False) is (known is True)


def test_a_poster_of_unknown_origin_is_not_used_for_an_episode() -> None:
    """An older server does not say, and it may be a still."""
    assert choose_art(episode(poster_url="/x")) == {}
    known = episode(poster_url="/x", poster_is_episode_still=False)
    assert choose_art(known)["poster"].link == "/x"


@pytest.mark.parametrize(
    ("row", "spoiler"),
    [
        ({"backdrop_is_episode_still": True}, True),
        ({"backdrop_is_episode_still": False}, False),
        ({}, True),
        ({"backdrop_is_episode_still": True, "user_state": {"played": True}}, False),
        ({"backdrop_is_episode_still": True, "position_seconds": 5, "runtime": 30}, False),
        ({"backdrop_is_episode_still": True, "user_data": {"is_in_progress": True}}, False),
        ({"backdrop_is_episode_still": True, "type": "movie"}, False),
    ],
)
def test_spoilers(row: dict[str, Any], spoiler: bool) -> None:
    """A frame, or what may be one, of an episode the profile has not started."""
    item = shape_item(episode(backdrop_url="/b", **{"type": "episode", **row}), shelf())
    assert item.get("spoiler", False) is spoiler


def test_the_thumbhash_belongs_to_a_picture_that_is_sent() -> None:
    """The poster's when there is one, otherwise the backdrop's."""
    both = {
        "poster_url": "/p",
        "poster_thumbhash": "P",
        "backdrop_url": "/b",
        "backdrop_thumbhash": "B",
    }
    assert shape(**both)["images"]["thumbhash"] == "P"
    assert shape(**both | {"poster_url": ""})["images"]["thumbhash"] == "B"
    assert "images" not in shape(poster_thumbhash="P")


def test_a_picture_keeps_its_name_while_its_signature_changes() -> None:
    """Only the path of a link says which picture it is."""
    assert Art("poster", "/a?sig=1").token == Art("poster", "/a?sig=2").token
    assert Art("poster", "/a?sig=1").token != Art("poster", "/b?sig=1").token


def test_finding_a_picture_again() -> None:
    """The same one, else another of its kind, but no still in place of artwork."""
    row = episode(
        still_url="/still",
        still_is_episode_still=True,
        series_backdrop_url="/series",
    )
    same = Art("backdrop", "/series").token
    found = find_art(row, "backdrop", same, still_allowed=False)
    assert found is not None
    assert found.link == "/series"
    only = episode(still_url="/still", still_is_episode_still=True)
    assert find_art(only, "backdrop", same, still_allowed=False) is None
    assert find_art(only, "backdrop", same, still_allowed=True) is not None
    assert find_art(only, "poster", same, still_allowed=True) is None


@pytest.mark.parametrize(
    ("width", "size"),
    [(None, 500), (1, 300), (300, 300), (301, 500), (501, 1000), (1000, 1000), (9000, 1000)],
)
def test_the_size_of_a_poster(width: int | None, size: int) -> None:
    """The next one up of those Silo keeps, and the largest beyond that."""
    assert poster_size(width) == size


# --------------------------------------------------------------------- details


def test_the_details_of_a_title() -> None:
    """Files are described without their names."""
    detail = shape_detail(
        {
            "content_id": "movie-1",
            "type": "movie",
            "tagline": "T",
            "studios": ["S", 3],
            "cast": [{"name": "A", "character": "B"}, {"name": ""}, "x", {"name": "C"}],
            "versions": [
                {"file_path": "/srv/x.mkv", "resolution": "1080p", "codec_video": "h264"},
                {"file_name": "y.mkv", "resolution": "1080p", "codec_video": "h264"},
                {"file_name": "only-a-name.mkv"},
                None,
            ],
        },
        shelf(),
    )
    assert detail["cast"] == [{"name": "A", "role": "B"}, {"name": "C"}]
    assert (detail["tagline"], detail["studios"]) == ("T", ["S"])
    assert detail["versions"] == ["1080p H264"]
    many = {"content_id": "m", "cast": [{"name": str(n)} for n in range(50)]}
    assert len(shape_detail(many, shelf())["cast"]) == CAST_LIMIT
    assert shape_detail({}, shelf()) == {}


@pytest.mark.parametrize(
    ("video", "address"),
    [
        (
            {"kind": "Trailer", "site": "YouTube", "site_key": "aB3_dE5-gH7"},
            "https://www.youtube.com/watch?v=aB3_dE5-gH7",
        ),
        ({"kind": "trailer", "site": "vimeo", "site_key": "123456"}, "https://vimeo.com/123456"),
        ({"kind": "clip", "site": "youtube", "site_key": "aB3_dE5-gH7"}, None),
        ({"kind": "trailer", "site": "elsewhere", "site_key": "aB3_dE5-gH7"}, None),
        ({"kind": "trailer", "site": "youtube", "site_key": "x&list=evil"}, None),
        ({"kind": "trailer", "site": "youtube", "site_key": "aB3_dE5-gH7\n"}, None),
        ({"kind": "trailer", "site": "vimeo", "site_key": "http://silo.local/"}, None),
        ({"kind": "trailer", "site": "youtube"}, None),
        ("x", None),
    ],
)
def test_trailers(video: Any, address: str | None) -> None:
    """Only sites that are known, by a key that looks like one."""
    assert trailer_url([video]) == address


def test_the_official_trailer_comes_first() -> None:
    """Whatever the order of the server."""
    videos = [
        {"kind": "trailer", "site": "vimeo", "site_key": "11111"},
        {"kind": "trailer", "site": "vimeo", "site_key": "22222", "is_official": True},
    ]
    assert trailer_url(videos) == "https://vimeo.com/22222"
    assert trailer_url(None) is None


def test_seasons_episodes_and_libraries() -> None:
    """Rows of the smaller lists, down to those that say nothing."""
    season = {"content_id": "s", "season_number": 0, "episode_count": 0, "user_data": None}
    assert shape_season(season, shelf()) == {"season_number": 0, "episode_count": 0}
    assert shape_season({"title": "x"}, shelf()) == {}

    row = {"content_id": "e", "season_number": 1, "episode_number": 1, "still_url": "/s"}
    item = shape_episode(row, "series-1", shelf(backdrop_size=500))
    assert (item["media_type"], item["series_id"]) == ("episode", "series-1")
    # Silo leaves the state out for an episode nobody touched.
    assert (item["watched"], item["spoiler"]) == (False, True)
    assert item["images"] == {"backdrop": "/pic/e/backdrop/500//s"}

    assert shape_library({"id": "1", "type": ""}) == {"id": "1", "name": "1"}
    assert shape_library({"name": "x"}) == {}


# --------------------------------------------------------------------- options

PROFILES = [
    {"id": "a", "name": "Marta", "has_pin": False},
    {"id": "b", "name": "Ines", "has_pin": True},
    {"id": "c", "name": "Old row"},
    {"name": "no id", "has_pin": True},
]


def choice(
    *chosen: str, account: Any = "1", with_pin: Any = (), option: str = "dashboard_profiles"
) -> dict[str, Any]:
    """Options with a choice and what was known when it was made."""
    known = {"account": account, "with_pin": with_pin}
    return {option: list(chosen), f"{option}_known": known}


@pytest.mark.parametrize(
    ("options", "released"),
    [
        ({}, {"a", "c"}),
        (choice(), set()),
        (choice("b", with_pin=["b"]), {"b"}),
        (choice("a", "gone"), {"a"}),
        (choice("a") | {"dashboard_profiles": "a"}, set()),
        # The PIN was not there when the profile was chosen.
        (choice("a", "b"), {"a"}),
        (choice("a", "b", with_pin=None), {"a"}),
        # Accepting a PIN does not choose the profile.
        (choice("a", with_pin=["b"]), {"a"}),
        # Made in another account.
        (choice("b", account="2", with_pin=["b"]), {"a", "c"}),
        (choice(account="2"), {"a", "c"}),
        # Nobody knows in which: only what the choice and the PIN both allow.
        (choice("b", account=None, with_pin=["b"]), set()),
        (choice("a", "b", account="", with_pin=["b"]), {"a"}),
        (choice(account=None), set()),
        ({"dashboard_profiles": ["b"]}, {"a", "c"}),
        ({"dashboard_profiles": ["b"], "dashboard_profiles_known": "1"}, {"a", "c"}),
        ({"dashboard_profiles_known": {"account": "1", "with_pin": ["b"]}}, {"a", "c"}),
    ],
)
def test_released_profiles(options: dict[str, Any], released: set[str]) -> None:
    """Without a choice that counts those without a PIN; with one the chosen."""
    assert released_profiles(options, PROFILES, account="1") == released


@pytest.mark.parametrize("stored", ["", None])
def test_a_choice_counts_while_the_account_stays_unknown(stored: Any) -> None:
    """A server that does not name the account must not make the choice useless."""
    options = choice("b", account=stored, with_pin=["b"])
    assert released_profiles(options, PROFILES, account="") == {"b"}
    assert released_profiles(choice(account=stored), PROFILES, account="") == set()


def test_a_choice_of_an_account_that_cannot_be_checked_only_hides() -> None:
    """One side knows its account and the other does not: nothing is released by it."""
    options = choice("a", "b", with_pin=["b"])
    assert released_profiles(options, PROFILES, account="1") == {"a", "b"}
    # The PIN that was accepted for account 1 is not accepted for an unknown one,
    # and a profile that was not chosen stays hidden.
    assert released_profiles(options, PROFILES, account="") == {"a"}
    assert released_profiles(choice(with_pin=["b"]), PROFILES, account="") == set()


def test_a_pin_set_later_counts() -> None:
    """Either reading may say so, and a profile that is gone is not released."""
    later = [{"id": "a", "has_pin": True}, {"id": "b", "has_pin": False}]
    assert released_profiles({}, PROFILES, later, account="1") == set()
    assert released_profiles(choice("a", "b", "c"), PROFILES, later, account="1") == set()
    accepted = choice("a", "b", "c", with_pin=["a"])
    assert released_profiles(accepted, PROFILES, later, account="1") == {"a"}


def test_what_is_stored_with_a_choice() -> None:
    """Of the profiles with a PIN those that were chosen, whichever reading told."""
    later = [{"id": "a", "has_pin": True}, {"id": "b", "has_pin": False}]
    assert protected_profiles(PROFILES) == {"b"}
    assert protected_profiles(PROFILES, later) == {"a", "b"}
    record = choice_record("1", ["c", "b"], {"a", "b"})
    assert record == {"account": "1", "with_pin": ["b"]}


def test_the_profiles_of_another_account_have_a_choice_of_their_own() -> None:
    """The choice for the dashboard says nothing about them, and the other way round."""
    calendars = {"account": "1", "option": "calendar_profiles"}
    default = released_profiles({}, PROFILES, account="1")
    options = choice("b", with_pin=["b"])
    assert released_profiles(options, PROFILES, **calendars) == default
    options = choice("b", with_pin=["b"], option="calendar_profiles")
    assert released_profiles(options, PROFILES, **calendars) == {"b"}
    assert released_profiles(options, PROFILES, account="1") == default


@pytest.mark.parametrize(
    ("options", "address"),
    [
        ({}, "http://silo.local:8070/item/x"),
        ({"public_url": ""}, "http://silo.local:8070/item/x"),
        ({"public_url": "https://silo.example/tv"}, "https://silo.example/tv/item/x"),
        ({"public_url": "https://silo.example/"}, "https://silo.example/item/x"),
        ({"public_url": "javascript:alert(1)"}, "http://silo.local:8070/item/x"),
    ],
)
def test_the_page_of_a_title(options: dict[str, Any], address: str) -> None:
    """Below the public address when there is one. Never a page that plays."""
    assert open_url(web_address(options, f"{BASE}/"), "x") == address


def test_an_id_cannot_leave_the_page_address() -> None:
    """Everything special is encoded."""
    assert open_url(BASE, "../watch/x?y#z") == f"{BASE}/item/..%2Fwatch%2Fx%3Fy%23z"
