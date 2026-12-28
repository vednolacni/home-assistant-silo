"""Rules that decide which catalog changes are news, and the catalog read."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from custom_components.silomatic.api import (
    MAX_CATALOG_IDS,
    SiloApiError,
    SiloAuthError,
    SiloClient,
    SiloConnectionError,
    SiloNotFoundError,
    SiloPermissionError,
    SiloRateLimitError,
    SiloUnavailableError,
)
from custom_components.silomatic.catalog import (
    CATCH_UP_COUNT,
    DEPARTURE_WAIT,
    LOCAL_HOLD,
    MAX_DETAIL_TRIES,
    OVERVIEW_LIMIT,
    RETRY_DELAY,
    SUMMARY_CHECKS,
    CatalogNews,
    card_title,
    catalog_card,
    read_library,
)
from custom_components.silomatic.const import (
    EVENT_LIBRARY_ITEM_ADDED,
    EVENT_LIBRARY_ITEM_REMOVED,
    EVENT_LIBRARY_ITEMS_ADDED,
    EVENT_LIBRARY_ITEMS_REMOVED,
    LATEST_COUNT,
    LIBRARY_EVENT_LIMIT,
)
from tests.fake_silo import FakeSilo

START = datetime(2026, 12, 20, 18, tzinfo=UTC)
PASSING = [
    SiloConnectionError("x"),
    SiloRateLimitError(429),
    SiloUnavailableError(503),
    SiloAuthError(401),
]
REFUSED = [SiloPermissionError(403), SiloNotFoundError(404), SiloApiError(422)]


class Bench:
    """The gate with a catalog, a clock and an event sink a test controls."""

    def __init__(self) -> None:
        self.elapsed = 0.0
        self.catalog: dict[str, dict[str, Any]] = {}
        self.hidden: set[str] = set()
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.lookups: list[list[str]] = []
        self.details: list[str] = []
        self.listing_error: Exception | None = None
        self.detail_error: Exception | None = None
        self.has_listing = True
        self.has_detail = True
        self.during_lookup: list[Any] = []
        self.news = CatalogNews(lambda name, data: self.events.append((name, data)))

    @property
    def now(self) -> float:
        return 5000.0 + self.elapsed

    @property
    def utcnow(self) -> datetime:
        return START + timedelta(seconds=self.elapsed)

    def put(
        self, content_id: str, *, age: float = 60, files: Sequence[str] = (), **fields: Any
    ) -> dict[str, Any]:
        item = {
            "content_id": content_id,
            "title": content_id.upper(),
            "type": "movie",
            "added_at": (self.utcnow - timedelta(seconds=age)).isoformat(),
            "versions": [{"file_id": file_id} for file_id in files or [f"file-of-{content_id}"]],
            **fields,
        }
        self.catalog[content_id] = item
        return item

    def match(self, local_id: str, content_id: str, **fields: Any) -> None:
        """Give an unmatched item its final id, as the server does."""
        item = self.catalog.pop(local_id)
        self.catalog[content_id] = {**item, "content_id": content_id, **fields}
        self.change(local_id, "removed")
        self.change(content_id, "added")

    def change(self, content_id: str, change: str = "added") -> None:
        self.news.note_change(content_id, change, self.now)

    def poll(self, kind: str = "movie") -> None:
        """Read the list of the newest items of a kind."""
        items = [item for item in self.catalog.values() if item["type"] == kind]
        items.sort(key=lambda item: item["added_at"], reverse=True)
        cards = [catalog_card(item) for item in items[:CATCH_UP_COUNT]]
        self.news.note_newest(kind, cards, self.now, self.utcnow)

    async def _listing(self, ids: Sequence[str]) -> list[dict[str, Any]]:
        assert len(ids) <= MAX_CATALOG_IDS
        self.lookups.append(list(ids))
        if self.listing_error is not None:
            raise self.listing_error
        rows = [self.catalog[key] for key in ids if key in self.catalog]
        for action in self.during_lookup:
            action()
        return rows

    async def _detail(self, content_id: str) -> dict[str, Any]:
        self.details.append(content_id)
        if self.detail_error is not None:
            raise self.detail_error
        if content_id not in self.catalog or content_id in self.hidden:
            raise SiloNotFoundError(404)
        return {**self.catalog[content_id], "overview": "Seen by the profile."}

    async def flush(self, after: float = 0) -> list[tuple[str, dict[str, Any]]]:
        """Flush and return the events it sent."""
        self.elapsed += after
        self.events.clear()
        sent = await self.news.flush(
            listing=self._listing if self.has_listing else None,
            detail=self._detail if self.has_detail else None,
            clock=lambda: self.now,
            utcnow=lambda: self.utcnow,
        )
        assert sent == len(self.events)
        return list(self.events)

    async def added(self, after: float = 0) -> list[str]:
        """Flush and return the ids it announced as added. Nothing else may be sent."""
        events = await self.flush(after)
        assert all(name == EVENT_LIBRARY_ITEM_ADDED for name, _ in events)
        return [data["content_id"] for _, data in events]

    def delay(self) -> float | None:
        return self.news.next_delay(self.now)


@pytest.fixture
def bench() -> Bench:
    """A gate that has seen the (empty) lists of both kinds."""
    made = Bench()
    made.poll("movie")
    made.poll("episode")
    return made


def removed(content_id: str) -> tuple[str, dict[str, Any]]:
    return (EVENT_LIBRARY_ITEM_REMOVED, {"content_id": content_id})


# ------------------------------------------------------------------ arrivals


async def test_arrival_is_announced_once(bench: Bench) -> None:
    bench.put("m1", year=2026)
    bench.change("m1")
    assert bench.delay() == 0
    [(name, data)] = await bench.flush()
    assert name == EVENT_LIBRARY_ITEM_ADDED
    assert data["media_type"] == "movie"
    assert "type" not in data
    assert data["overview"] == "Seen by the profile."
    assert bench.delay() is None
    # Again by a second library, and by the list of the newest items.
    bench.change("m1")
    bench.poll()
    assert await bench.flush() == []


@pytest.mark.parametrize(
    "fields",
    [
        {"type": "series"},
        {"type": "season"},
        {"age": 25 * 3600},
        {"added_at": None},
        {"added_at": "soon"},
    ],
)
async def test_what_is_no_new_movie_or_episode_is_dropped(
    bench: Bench, fields: dict[str, Any]
) -> None:
    bench.put("x", **fields)
    bench.change("x")
    assert await bench.flush() == []
    assert bench.delay() is None


async def test_arrival_that_is_gone_again_is_dropped(bench: Bench) -> None:
    bench.change("m1")
    assert await bench.flush() == []
    assert bench.delay() is None
    assert bench.details == []


async def test_order_of_arrival_does_not_matter(bench: Bench) -> None:
    """A large scan is reported late and out of step with ``added_at``."""
    bench.put("new", age=10)
    bench.change("new")
    assert await bench.added() == ["new"]
    bench.put("older", age=3600)
    bench.change("older")
    assert await bench.added(after=300) == ["older"]


async def test_item_hidden_from_the_profile_is_not_announced(bench: Bench) -> None:
    bench.put("m1")
    bench.hidden.add("m1")
    bench.change("m1")
    assert await bench.flush() == []
    assert bench.delay() is None


async def test_without_a_profile_the_listing_is_enough(bench: Bench) -> None:
    bench.has_detail = False
    bench.put("m1")
    bench.change("m1")
    assert await bench.added() == ["m1"]


async def test_ids_are_looked_up_in_chunks(bench: Bench) -> None:
    names = [f"m{number}" for number in range(MAX_CATALOG_IDS + 1)]
    for name in names:
        bench.put(name)
        bench.change(name)
    [(event_type, data)] = await bench.flush()
    assert event_type == EVENT_LIBRARY_ITEMS_ADDED
    # Named is only what was read as the profile, and that has a limit.
    assert data == {"count": len(names), "content_ids": names[:SUMMARY_CHECKS]}
    assert [len(ids) for ids in bench.lookups] == [MAX_CATALOG_IDS, 1]
    assert bench.details == names[:SUMMARY_CHECKS]
    for name in names:
        bench.change(name)
    assert await bench.flush() == []


async def test_summary_starts_above_the_limit_and_counts_news_only(bench: Bench) -> None:
    for number in range(LIBRARY_EVENT_LIMIT):
        bench.put(f"m{number}")
        bench.change(f"m{number}")
    bench.put("s1", type="series")
    bench.change("s1")
    assert len(await bench.added()) == LIBRARY_EVENT_LIMIT


async def test_summary_leaves_out_what_the_profile_cannot_see(bench: Bench) -> None:
    seen = [f"m{number}" for number in range(LIBRARY_EVENT_LIMIT + 2)]
    for name in (*seen, "h1", "h2"):
        bench.put(name)
        bench.change(name)
    bench.hidden = {"h1", "h2"}
    assert await bench.flush() == [
        (EVENT_LIBRARY_ITEMS_ADDED, {"count": len(seen), "content_ids": seen})
    ]


async def test_items_left_after_the_check_are_announced_one_by_one(bench: Bench) -> None:
    for name in ("m1", "m2", *(f"h{number}" for number in range(LIBRARY_EVENT_LIMIT))):
        bench.put(name)
        bench.change(name)
    bench.hidden = set(bench.catalog) - {"m1", "m2"}
    assert await bench.added() == ["m1", "m2"]
    # What was read for the check is not read again.
    assert len(bench.details) == LIBRARY_EVENT_LIMIT + 2


async def test_import_into_a_hidden_library_is_silent(bench: Bench) -> None:
    names = [f"h{number}" for number in range(200)]
    for name in names:
        bench.put(name)
        bench.change(name)
    bench.hidden = set(names)
    assert await bench.flush() == []
    assert len(bench.details) == SUMMARY_CHECKS
    assert bench.delay() is None


async def test_listed_items_of_a_summary_need_no_read(bench: Bench) -> None:
    names = [f"m{number}" for number in range(30)]
    for name in names:
        bench.put(name)
        bench.change(name)
    bench.poll()
    [(_, data)] = await bench.flush()
    assert data == {"count": 30, "content_ids": names}
    assert bench.details == []


async def test_summary_waits_for_an_answer_but_not_for_ever(bench: Bench) -> None:
    for number in range(LIBRARY_EVENT_LIMIT + 1):
        bench.put(f"m{number}")
        bench.change(f"m{number}")
    bench.detail_error = SiloUnavailableError(503)
    assert await bench.flush() == []
    assert bench.delay() == RETRY_DELAY
    bench.detail_error = None
    [(_, data)] = await bench.flush(after=RETRY_DELAY)
    assert data["count"] == len(data["content_ids"]) == LIBRARY_EVENT_LIMIT + 1

    for number in range(LIBRARY_EVENT_LIMIT + 1):
        bench.put(f"n{number}")
        bench.change(f"n{number}")
    bench.detail_error = SiloUnavailableError(503)
    for _ in range(MAX_DETAIL_TRIES):
        assert await bench.flush(after=RETRY_DELAY) == []
    assert bench.delay() is None


# ------------------------------------------------------------------ failures


@pytest.mark.parametrize("error", PASSING)
async def test_failed_lookup_keeps_the_ids(bench: Bench, error: Exception) -> None:
    bench.put("m1")
    bench.change("m1")
    bench.change("gone", "removed")
    bench.listing_error = error
    assert await bench.flush(after=DEPARTURE_WAIT) == []
    assert bench.delay() == RETRY_DELAY
    bench.listing_error = None
    events = await bench.flush(after=RETRY_DELAY)
    assert sorted(name for name, _ in events) == [
        EVENT_LIBRARY_ITEM_ADDED,
        EVENT_LIBRARY_ITEM_REMOVED,
    ]


@pytest.mark.parametrize("error", REFUSED)
async def test_refused_lookup_drops_the_ids(bench: Bench, error: Exception) -> None:
    bench.put("m1")
    bench.change("m1")
    bench.change("gone", "removed")
    bench.listing_error = error
    assert await bench.flush(after=DEPARTURE_WAIT) == []
    assert bench.delay() is None
    # The lists of the newest items still find it.
    bench.poll()
    assert await bench.added() == ["m1"]


@pytest.mark.parametrize("error", PASSING)
async def test_failed_detail_keeps_the_arrival(bench: Bench, error: Exception) -> None:
    bench.put("m1")
    bench.change("m1")
    bench.detail_error = error
    assert await bench.flush() == []
    assert bench.delay() == RETRY_DELAY
    bench.detail_error = None
    assert await bench.added(after=RETRY_DELAY) == ["m1"]


async def test_details_are_given_up_in_the_end(bench: Bench) -> None:
    bench.put("bad")
    bench.change("bad")
    bench.detail_error = SiloUnavailableError(500)
    for _ in range(MAX_DETAIL_TRIES - 1):
        assert await bench.flush(after=RETRY_DELAY) == []
    # The administrator listing knows the title, but nothing says that the
    # profile may see it.
    assert await bench.flush(after=RETRY_DELAY) == []
    assert bench.delay() is None
    # Once a list shows it to the profile, it is news after all.
    bench.detail_error = None
    bench.news.note_newest("movie", [], bench.now, bench.utcnow)
    bench.poll()
    assert await bench.added() == ["bad"]


async def test_nothing_waits_for_ever(bench: Bench) -> None:
    bench.put("m1")
    bench.change("m1")
    bench.change("gone", "removed")
    bench.listing_error = SiloUnavailableError(503)
    await bench.flush()
    await bench.flush(after=25 * 3600)
    assert bench.delay() is None


# ---------------------------------------------------------------- departures


async def test_removal_is_confirmed_after_a_while(bench: Bench) -> None:
    bench.change("m1", "removed")
    assert bench.delay() == DEPARTURE_WAIT
    assert await bench.flush(after=DEPARTURE_WAIT - 1) == []
    assert bench.lookups == []
    assert await bench.flush(after=1) == [removed("m1")]
    assert bench.delay() is None


async def test_leaving_one_of_two_libraries_is_no_removal(bench: Bench) -> None:
    bench.put("m1", age=10**7)
    bench.change("m1", "added")
    bench.change("m1", "removed")
    assert await bench.flush() == []
    assert await bench.flush(after=DEPARTURE_WAIT) == []
    assert bench.delay() is None


async def test_replaced_file_is_neither_removed_nor_added(bench: Bench) -> None:
    item = bench.put("m1", age=10**7)
    del bench.catalog["m1"]
    bench.change("m1", "removed")
    await bench.flush(after=60)
    bench.catalog["m1"] = item
    bench.change("m1")
    assert await bench.flush() == []
    assert await bench.flush(after=DEPARTURE_WAIT) == []


async def test_removed_title_can_be_announced_again(bench: Bench) -> None:
    bench.put("m1")
    bench.change("m1")
    assert await bench.added() == ["m1"]
    del bench.catalog["m1"]
    bench.change("m1", "removed")
    assert await bench.flush(after=DEPARTURE_WAIT) == [removed("m1")]
    bench.put("m1", age=0)
    bench.change("m1")
    assert await bench.added(after=60) == ["m1"]


async def test_removed_frame_alone_does_not_forget(bench: Bench) -> None:
    bench.put("m1")
    bench.change("m1")
    await bench.flush()
    bench.change("m1", "removed")
    bench.change("m1", "added")
    assert await bench.flush() == []
    assert await bench.flush(after=DEPARTURE_WAIT) == []


async def test_many_removals_are_summed_up(bench: Bench) -> None:
    names = [f"m{number}" for number in range(60)]
    for name in names:
        bench.change(name, "removed")
    assert await bench.flush(after=DEPARTURE_WAIT) == [
        (EVENT_LIBRARY_ITEMS_REMOVED, {"count": 60, "content_ids": names[:50]})
    ]


async def test_changes_during_the_lookup_count(bench: Bench) -> None:
    bench.change("m1", "removed")
    bench.elapsed = DEPARTURE_WAIT

    def back() -> None:
        bench.during_lookup.clear()
        bench.put("m1")
        bench.change("m1")

    bench.during_lookup.append(back)
    assert await bench.flush() == []
    assert await bench.added() == ["m1"]
    assert bench.delay() is None


# ----------------------------------------------------------- unmatched files


async def test_match_within_the_hold_is_announced_once(bench: Bench) -> None:
    bench.put("local-1", files=["7"])
    bench.change("local-1")
    assert await bench.flush() == []
    assert bench.lookups == []
    assert bench.delay() == LOCAL_HOLD
    bench.elapsed += 60
    bench.match("local-1", "movie-tmdb-1", title="Granite Tide")
    assert await bench.added() == ["movie-tmdb-1"]
    assert await bench.flush(after=DEPARTURE_WAIT) == []
    assert bench.delay() is None


async def test_match_after_the_hold_is_a_move(bench: Bench) -> None:
    bench.put("local-1", files=["7"])
    bench.change("local-1")
    assert await bench.added(after=LOCAL_HOLD) == ["local-1"]
    bench.elapsed += 60
    bench.match("local-1", "movie-tmdb-1")
    bench.put("movie-tmdb-2")
    bench.change("movie-tmdb-2")
    assert await bench.added() == ["movie-tmdb-2"]
    bench.poll()
    assert await bench.flush(after=DEPARTURE_WAIT) == []
    bench.change("movie-tmdb-1")
    assert await bench.flush() == []


async def test_match_is_recognized_after_the_departure(bench: Bench) -> None:
    """An outage can put the lookup of both ids into one flush."""
    bench.put("local-1", files=["7"])
    bench.change("local-1")
    await bench.flush(after=LOCAL_HOLD)
    bench.match("local-1", "movie-tmdb-1")
    assert await bench.flush(after=DEPARTURE_WAIT) == []


async def test_match_onto_an_item_that_was_there_is_no_news(bench: Bench) -> None:
    bench.put("movie-tmdb-1", age=10**7)
    bench.put("local-1")
    bench.change("local-1")
    del bench.catalog["local-1"]
    bench.change("local-1", "removed")
    assert await bench.flush(after=LOCAL_HOLD) == []


async def test_match_of_an_item_that_was_listed_at_the_start() -> None:
    bench = Bench()
    bench.put("local-1", files=["7"])
    bench.poll()
    assert bench.delay() == 0
    assert await bench.flush() == []
    assert bench.lookups == [["local-1"]]
    bench.match("local-1", "movie-tmdb-1")
    assert await bench.flush(after=30) == []


# ------------------------------------------------------ lists of the newest


@pytest.fixture
def polling(bench: Bench) -> Bench:
    """A gate that hears of changes from the lists only."""
    bench.has_listing = False
    return bench


async def test_first_list_is_no_news() -> None:
    bench = Bench()
    bench.put("m1")
    bench.poll()
    assert await bench.flush() == []


async def test_each_kind_starts_on_its_own() -> None:
    bench = Bench()
    bench.has_listing = False
    bench.put("m1", age=7200)
    bench.put("e1", age=60, type="episode")
    bench.poll("movie")
    assert await bench.flush() == []
    # The first list of episodes could not be read before.
    bench.poll("episode")
    assert await bench.flush() == []
    bench.put("e2", age=30, type="episode")
    bench.poll("episode")
    assert await bench.added() == ["e2"]


async def test_polling_finds_everything_that_is_new(polling: Bench) -> None:
    for number in range(8):
        polling.put(f"e{number}", type="episode", age=number)
    polling.poll("episode")
    assert len(await polling.added()) == 8
    for number in range(20):
        polling.put(f"n{number}", type="episode", age=number)
    polling.poll("episode")
    [(name, data)] = await polling.flush()
    assert (name, data["count"]) == (EVENT_LIBRARY_ITEMS_ADDED, 20)


async def test_old_item_that_moves_up_the_list_is_no_news() -> None:
    bench = Bench()
    bench.has_listing = False
    for number in range(CATCH_UP_COUNT + 1):
        bench.put(f"m{number}", age=60 + number)
    bench.poll()
    del bench.catalog["m0"]
    bench.poll()
    assert await bench.flush() == []


async def test_list_and_socket_share_the_gate(bench: Bench) -> None:
    bench.put("m1")
    bench.poll()
    bench.change("m1")
    assert await bench.added() == ["m1"]
    bench.poll()
    bench.change("m1")
    assert await bench.flush() == []


async def test_listed_item_needs_no_detail(bench: Bench) -> None:
    bench.put("m1", runtime=90)
    bench.poll()
    [(_, data)] = await bench.flush()
    assert data["runtime"] == 90
    assert bench.lookups == [["m1"]]
    assert bench.details == []


async def test_polled_match_within_the_hold(polling: Bench) -> None:
    polling.put("local-1", files=["7"])
    polling.poll()
    assert await polling.flush() == []
    item = polling.catalog.pop("local-1")
    polling.catalog["movie-tmdb-1"] = {**item, "content_id": "movie-tmdb-1"}
    assert await polling.flush(after=LOCAL_HOLD) == []
    polling.poll()
    assert await polling.added() == ["movie-tmdb-1"]


async def test_polled_match_after_the_hold(polling: Bench) -> None:
    polling.put("local-1", files=["7"])
    polling.poll()
    assert await polling.added(after=LOCAL_HOLD) == ["local-1"]
    item = polling.catalog.pop("local-1")
    polling.catalog["movie-tmdb-1"] = {**item, "content_id": "movie-tmdb-1"}
    polling.put("movie-tmdb-2")
    polling.poll()
    assert await polling.added() == ["movie-tmdb-2"]


async def test_failed_identity_check_is_repeated(polling: Bench) -> None:
    polling.put("local-1")
    polling.poll()
    polling.detail_error = SiloConnectionError("x")
    assert await polling.flush(after=LOCAL_HOLD) == []
    assert polling.delay() == RETRY_DELAY
    polling.detail_error = None
    assert await polling.added(after=RETRY_DELAY) == ["local-1"]


async def test_server_clock_ahead_does_not_repeat_news(polling: Bench) -> None:
    polling.put("m1", age=-600)
    polling.poll()
    assert await polling.added() == ["m1"]
    polling.elapsed += 24 * 3600 + 60
    polling.poll()
    assert await polling.flush() == []


# --------------------------------------------------------------------- cards


def test_card_keeps_the_stable_part() -> None:
    card = catalog_card(
        {
            "content_id": "m1",
            "type": "movie",
            "title": "Granite Tide",
            "genres": [],
            "year": None,
            "poster_url": "/x",
            "overview": "a" * (OVERVIEW_LIMIT + 1),
        }
    )
    assert card.keys() == {"content_id", "media_type", "title", "overview"}
    assert card["media_type"] == "movie"
    assert len(card["overview"]) == OVERVIEW_LIMIT
    assert catalog_card(card) == card


def test_the_day_an_episode_airs_has_two_names() -> None:
    """A list calls it the release date. Of a movie that is another day."""
    episode = {"content_id": "e1", "type": "episode", "title": "Low Water"}
    assert catalog_card({**episode, "release_date": "2026-05-01"})["air_date"] == "2026-05-01"
    both = {**episode, "release_date": "2026-05-01", "air_date": "2026-05-02"}
    assert catalog_card(both)["air_date"] == "2026-05-02"
    assert "air_date" not in catalog_card(episode)
    assert "air_date" not in catalog_card(
        {**episode, "type": "movie", "release_date": "2026-05-01"}
    )
    # A card that is made into a card again keeps it.
    card = catalog_card({**episode, "release_date": "2026-05-01"})
    assert catalog_card(card) == card


@pytest.mark.parametrize(
    ("fields", "title"),
    [
        ({}, "Harbor S02E03 - Low Water"),
        ({"episode_labels": "air_date", "air_date": "2026-05-01"}, "Harbor 2026-05-01 - Low Water"),
        ({"episode_labels": "air_date"}, "Harbor S02E03 - Low Water"),
        ({"episode_labels": "other", "air_date": "2026-05-01"}, "Harbor S02E03 - Low Water"),
        ({"season_number": None}, "Harbor - Low Water"),
        ({"title": "Harbor"}, "Harbor S02E03"),
        ({"series_title": None}, "Low Water"),
        ({"series_title": None, "title": None}, None),
    ],
)
def test_card_title(fields: dict[str, Any], title: str | None) -> None:
    card = {
        "title": "Low Water",
        "series_title": "Harbor",
        "season_number": 2,
        "episode_number": 3,
        **fields,
    }
    assert card_title(card) == title


# ------------------------------------------------------------ periodic read


async def test_read_library(silo: FakeSilo, user_client: SiloClient, viewer: Any) -> None:
    library = silo.add_library("Films")
    for number in range(8):
        silo.add_item(f"Film {number}", library=library)
    silo.add_item("Harbor", kind="series", library=library)
    profile_id = silo.profiles[viewer["id"]][0]["id"]
    reading = await read_library(user_client, profile_id)
    assert reading.data.totals == {"movie": 8, "series": 1, "episode": 0}
    assert [card["title"] for card in reading.data.latest["movie"]] == [
        f"Film {number}" for number in range(7, 7 - LATEST_COUNT, -1)
    ]
    assert len(reading.newest["movie"]) == 8
    assert reading.newest["episode"] == []
    assert [item.name for item in reading.data.libraries] == ["Films"]
    limits = {
        record.query["type"]: record.query["limit"] for record in silo.requests_to("/catalog")
    }
    assert limits == {"movie": "50", "series": "1", "episode": "50"}


async def test_read_library_without_one_kind(
    silo: FakeSilo, user_client: SiloClient, viewer: Any
) -> None:
    profile_id = silo.profiles[viewer["id"]][0]["id"]
    silo.fail("/catalog", 503, times=1)
    reading = await read_library(user_client, profile_id)
    assert set(reading.data.totals) == {"series", "episode"}
    assert set(reading.newest) == {"episode"}
    silo.fail("/catalog", 503)
    with pytest.raises(SiloUnavailableError):
        await read_library(user_client, profile_id)


async def test_gate_with_the_real_client(silo: FakeSilo, admin_client: SiloClient) -> None:
    library = silo.add_library("Films")
    now = datetime.now(UTC)
    item = silo.add_item("Granite Tide", library=library, added_at=now.isoformat())
    profile_id = silo.profiles[silo.owner["id"]][0]["id"]
    events: list[str] = []
    news = CatalogNews(lambda name, data: events.append(f"{name} {data['content_id']}"))

    async def detail(content_id: str) -> dict[str, Any]:
        return await admin_client.catalog_item(profile_id, content_id)

    news.note_change(item["content_id"], "added", 0)
    news.note_change("gone", "removed", 0)
    await news.flush(
        listing=admin_client.admin_catalog_items,
        detail=detail,
        clock=lambda: DEPARTURE_WAIT,
        utcnow=lambda: now,
    )
    assert events == [
        f"{EVENT_LIBRARY_ITEM_REMOVED} gone",
        f"{EVENT_LIBRARY_ITEM_ADDED} {item['content_id']}",
    ]
