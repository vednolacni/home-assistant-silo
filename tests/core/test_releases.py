"""The release calendar: windows, titles, times and words."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from itertools import pairwise
from typing import Any

import pytest

from custom_components.silomatic.api import SiloApiError, SiloClient, SiloPermissionError
from custom_components.silomatic.releases import (
    MAX_DAYS,
    Release,
    Window,
    between,
    current,
    describe,
    near_window,
    parse_releases,
    pieces,
    release_title,
    window_of,
)
from tests.fake_silo import FakeSilo

#: Two hours ahead of UTC, like a summer in Central Europe.
EAST = timezone(timedelta(hours=2))
TODAY = date(2026, 12, 20)


def day_of(*rows: dict[str, Any], day: str = "2026-12-20") -> dict[str, Any]:
    return {"events": [{"date": day, "items": list(rows)}]}


def episode(**fields: Any) -> dict[str, Any]:
    return {
        "content_id": "e1",
        "type": "episode",
        "title": "Harbor Lights",
        "episode_title": "Pilot",
        "season_number": 2,
        "episode_number": 5,
        "air_date": "2026-12-20",
        "local_air_date": "2026-12-20",
        "badges": [],
        "watched": False,
        **fields,
    }


# --------------------------------------------------------------------- windows


def test_the_kept_window_is_the_longest_silo_answers() -> None:
    window = near_window(TODAY)

    assert window == Window(date(2026, 12, 19), date(2027, 1, 18))
    assert (window.last - window.first).days == 30


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        # The end is not part of a span: midnight does not add a day.
        ("2026-12-20T00:00+02:00", "2026-12-21T00:00+02:00", ("2026-12-20", "2026-12-20")),
        ("2026-12-20T00:00+02:00", "2026-12-21T00:01+02:00", ("2026-12-20", "2026-12-21")),
        # The days are those of the zone, not those of the moments given.
        ("2026-12-20T22:30+00:00", "2026-12-20T23:00+00:00", ("2026-12-21", "2026-12-21")),
        # An empty span still has a day.
        ("2026-12-20T00:00+02:00", "2026-12-20T00:00+02:00", ("2026-12-20", "2026-12-20")),
    ],
)
def test_a_span_becomes_local_days(start: str, end: str, expected: tuple[str, str]) -> None:
    window = window_of(datetime.fromisoformat(start), datetime.fromisoformat(end), EAST)

    assert (window.first.isoformat(), window.last.isoformat()) == expected


def test_pieces_cover_a_window_without_gaps_and_overlaps() -> None:
    window = Window(date(2026, 11, 28), date(2027, 1, 5))

    parts = pieces(window)

    assert parts[0].first <= window.first
    assert window.last <= parts[-1].last
    for part in parts:
        assert (part.last - part.first).days == 29
    for before, after in pairwise(parts):
        assert after.first == before.last + timedelta(days=1)


def test_two_windows_that_overlap_ask_for_the_same_pieces() -> None:
    first = pieces(Window(date(2026, 12, 1), date(2027, 1, 10)))
    second = pieces(Window(date(2026, 12, 7), date(2027, 1, 10)))

    assert set(second) <= set(first)


def test_a_year_is_bounded() -> None:
    longest = Window(TODAY, TODAY + timedelta(days=MAX_DAYS - 1))

    assert len(pieces(longest)) <= 14
    with pytest.raises(ValueError, match="366"):
        pieces(Window(longest.first, longest.last + timedelta(days=1)))


def test_the_ends_of_the_calendar_do_not_fail() -> None:
    assert pieces(Window(date.min, date.min))[0].first == date.min
    assert pieces(Window(date.max, date.max))[-1].last == date.max


# ---------------------------------------------------------------------- titles


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (episode(), "Harbor Lights S02E05 · Pilot"),
        (episode(episode_title=None), "Harbor Lights S02E05"),
        (episode(season_number=12, episode_number=104), "Harbor Lights S12E104 · Pilot"),
        ({"title": "Granite Tide", "type": "movie"}, "Granite Tide"),
        # A season whose episodes Silo does not know yet.
        (episode(episode_number=None, episode_title="Season 2"), "Harbor Lights · Season 2"),
        (episode(episode_number=None, episode_title=""), "Harbor Lights S02"),
        ({"title": None}, ""),
    ],
)
def test_titles(row: dict[str, Any], expected: str) -> None:
    assert release_title(row) == expected


# ----------------------------------------------------------------------- times


def test_a_known_time_gives_half_an_hour() -> None:
    (release,) = parse_releases(day_of(episode(air_at="2026-12-20T19:00:00Z")))

    assert release.start == datetime(2026, 12, 20, 19, tzinfo=UTC)
    assert release.end == datetime(2026, 12, 20, 19, 30, tzinfo=UTC)


def test_without_a_time_the_whole_local_day_counts() -> None:
    (release,) = parse_releases(day_of(episode(local_air_date="2026-12-21")))

    assert (release.start, release.end) == (date(2026, 12, 21), date(2026, 12, 22))
    assert not isinstance(release.start, datetime)
    assert release.span(EAST) == (
        datetime(2026, 12, 20, 22, tzinfo=UTC),
        datetime(2026, 12, 21, 22, tzinfo=UTC),
    )


def test_the_day_of_the_group_stands_in_for_a_missing_date() -> None:
    row = episode(local_air_date=None, air_date="soon")

    (release,) = parse_releases(day_of(row, day="2026-12-23"))

    assert release.start == date(2026, 12, 23)


@pytest.mark.parametrize(
    "document",
    [
        None,
        [],
        {},
        {"events": None},
        {"events": [None, {"date": "2026-12-20", "items": None}]},
        day_of("text"),  # type: ignore[arg-type]
        day_of(episode(title="", episode_title="", season_number=None)),
        day_of(episode(local_air_date="9999-12-31", air_date=None), day="9999-12-31"),
        day_of(episode(local_air_date=None, air_date=None), day="?"),
    ],
)
def test_what_cannot_be_read_is_left_out(document: Any) -> None:
    assert parse_releases(document) == []


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"local_air_date": "0001-01-01"}, date(2026, 12, 20)),
        ({"local_air_date": "0001-01-01", "air_date": "1899-12-31"}, date(2026, 12, 24)),
        ({"air_at": "0001-01-01T00:00:00Z"}, date(2026, 12, 20)),
        ({"air_at": "0001-01-01T00:00:00+02:00"}, date(2026, 12, 20)),
        ({"local_air_date": "1900-01-01"}, date(1900, 1, 1)),
        # At the other end a time zone could lead out of the calendar.
        ({"air_at": "9999-12-31T23:00:00Z"}, date(2026, 12, 20)),
        ({"air_at": "9999-12-31T23:00:00Z", "local_air_date": None}, date(2026, 12, 20)),
        (
            {"air_at": "9999-12-31T23:00:00Z", "local_air_date": "9999-12-31", "air_date": None},
            date(2026, 12, 24),
        ),
        ({"local_air_date": "9998-12-31"}, date(9998, 12, 31)),
    ],
)
def test_an_unknown_date_gives_way_to_the_next_one(fields: dict[str, Any], expected: date) -> None:
    (release,) = parse_releases(day_of(episode(**fields), day="2026-12-24"))

    assert release.start == expected


def test_a_release_without_a_real_date_does_not_break_the_others() -> None:
    """East of UTC the first midnight of all lies before the calendar begins."""
    nothing = dict.fromkeys(("local_air_date", "air_date"), "0001-01-01")
    document = {
        "events": [
            {"date": "0001-01-01", "items": [episode(air_at="0001-01-01T00:00:00Z", **nothing)]},
            {"date": "2026-12-20", "items": [episode()]},
        ]
    }

    releases = parse_releases(document)

    assert [release.start for release in releases] == [TODAY]
    start = datetime(2026, 12, 20, 10, tzinfo=EAST)
    assert current(releases, start, EAST) is releases[0]
    assert between(releases, start, start + timedelta(hours=1), EAST) == releases


# ----------------------------------------------------------------------- words


def test_notes_become_words_in_a_fixed_order() -> None:
    row = episode(badges=["finale", "season_premiere", "something_new", 7], watched=True)
    (release,) = parse_releases(day_of(row))
    words = {"season_premiere": "Season premiere", "finale": "Season finale", "watched": "Watched"}

    assert release.notes == ("season_premiere", "finale", "watched")
    assert describe(release, words) == "Season premiere, Season finale, Watched"
    # A word that has no text is left out, never shown as its key.
    assert describe(release, {"finale": "Season finale"}) == "Season finale"
    assert describe(release, {}) is None


# ------------------------------------------------------------------- selection


def at(hour: int, title: str = "x") -> Release:
    start = datetime(2026, 12, 20, hour, tzinfo=UTC)
    return Release("c", title, start, start + timedelta(minutes=30))


def test_between_takes_what_overlaps_in_order() -> None:
    all_day = Release("d", "day", TODAY, TODAY + timedelta(days=1))
    releases = [at(20, "late"), at(18, "early"), all_day, at(23, "after")]

    found = between(
        releases,
        datetime(2026, 12, 20, 18, 15, tzinfo=UTC),
        datetime(2026, 12, 20, 21, tzinfo=UTC),
        UTC,
    )

    assert [release.title for release in found] == ["day", "early", "late"]


def test_between_leaves_out_what_only_touches() -> None:
    start = datetime(2026, 12, 20, 18, 30, tzinfo=UTC)

    assert between([at(18), at(20)], start, datetime(2026, 12, 20, 20, tzinfo=UTC), UTC) == []


@pytest.mark.parametrize(
    ("hour", "minute", "expected"),
    [(17, 0, "early"), (18, 10, "early"), (18, 30, "late"), (20, 30, None)],
)
def test_current_is_what_is_on_or_next(hour: int, minute: int, expected: str | None) -> None:
    now = datetime(2026, 12, 20, hour, minute, tzinfo=UTC)

    release = current([at(20, "late"), at(18, "early")], now, UTC)

    assert (release.title if release else None) == expected


# ------------------------------------------------------------------ the server


async def test_the_calendar_of_a_profile(
    silo: FakeSilo, make_client: Callable[..., SiloClient], admin_key: str
) -> None:
    """The kept window is accepted, and only what the profile follows is in it."""
    owner = silo.profiles[silo.owner["id"]][0]["id"]
    silo.add_release(
        "Harbor Lights",
        datetime(2026, 12, 22, 20, tzinfo=UTC),
        episode_title="Pilot",
        season_number=1,
        episode_number=1,
        badges=["series_premiere"],
    )
    silo.add_release("Granite Tide", date(2026, 12, 21), kind="movie", badges=["digital"])
    silo.add_release("Not followed", TODAY, kind="movie", followed_by=())
    window = near_window(TODAY)

    document = await make_client(admin_key).release_calendar(
        owner, window.first, window.last, "UTC"
    )

    assert [(release.title, release.notes) for release in parse_releases(document)] == [
        ("Granite Tide", ("digital",)),
        ("Harbor Lights S01E01 · Pilot", ("series_premiere",)),
    ]
    (sent,) = silo.requests_to("/calendar")
    assert sent.query["filter"] == "following"
    assert sent.profile_id == owner


async def test_silo_refuses_a_longer_window_and_a_scoped_key(
    silo: FakeSilo, make_client: Callable[..., SiloClient], admin_key: str
) -> None:
    owner = silo.profiles[silo.owner["id"]][0]["id"]
    window = near_window(TODAY)

    with pytest.raises(SiloApiError) as refused:
        await make_client(admin_key).release_calendar(
            owner, window.first, window.last + timedelta(days=1), "UTC"
        )
    assert refused.value.status == 422

    scoped = silo.add_key(scopes=("admin:monitor:read", "catalog:read", "watch:read"))
    with pytest.raises(SiloPermissionError):
        await make_client(scoped).release_calendar(owner, TODAY, TODAY, "UTC")
