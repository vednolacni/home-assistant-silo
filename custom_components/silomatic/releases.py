"""Upcoming releases: what Silo's calendar says, as entries of a calendar.

Silo answers with the episodes and movies that come out in a window of days,
grouped by day. Here its rows become releases with a start, an end and a title,
and any span of time becomes the windows Silo accepts. The words of a
description are passed in, because they depend on the language, and this module
does not import Home Assistant.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any, Final

from .models import parse_datetime

#: Days the entity keeps in memory: from yesterday to this many days ahead.
#: Together that is the longest window Silo answers, 31 days.
DAYS_AHEAD: Final = 29
#: Days of one read for a span that is not in memory.
PIECE_DAYS: Final = 30
#: The longest span that is read when somebody asks for it. A year touches at
#: most 14 pieces.
MAX_DAYS: Final = 366
#: Silo tells when an episode airs, not how long it is.
AIRING: Final = timedelta(minutes=30)
#: Servers write a date they do not know as one in the year 1. Nothing real is
#: older than this.
FIRST_YEAR: Final = 1900
#: Moments of the last year of all cannot be put into every time zone.
LAST_YEAR: Final = date.max.year - 1

#: What is put into words, in the order of a description. The badges are
#: Silo's own; ``watched`` is a member of its own.
WORDS: Final = (
    "series_premiere",
    "season_premiere",
    "finale",
    "digital",
    "physical",
    "watched",
)


@dataclass(frozen=True, slots=True)
class Window:
    """Whole days, the last one included."""

    first: date
    last: date

    def covers(self, other: Window) -> bool:
        """Whether every day of the other window lies in this one."""
        return self.first <= other.first and other.last <= self.last


@dataclass(frozen=True, slots=True)
class Release:
    """One episode or movie that comes out."""

    content_id: str
    title: str
    #: Both are dates (the end is the day after) or both are moments.
    start: date | datetime
    end: date | datetime
    #: Which of ``WORDS`` apply.
    notes: tuple[str, ...] = ()

    def span(self, zone: tzinfo) -> tuple[datetime, datetime]:
        """Start and end as moments; a day begins at midnight of the zone."""
        return _moment(self.start, zone), _moment(self.end, zone)


def _moment(value: date | datetime, zone: tzinfo) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.combine(value, time(), zone).astimezone(UTC)


def near_window(today: date) -> Window:
    """The days that are kept in memory."""
    return Window(today - timedelta(days=1), today + timedelta(days=DAYS_AHEAD))


def window_of(start: datetime, end: datetime, zone: tzinfo) -> Window:
    """The local days that a span of time touches. Its end is not part of it."""
    first = start.astimezone(zone).date()
    last = (end - timedelta(microseconds=1)).astimezone(zone).date()
    return Window(first, max(first, last))


def pieces(window: Window) -> list[Window]:
    """Cut a window into the reads that answer it.

    The pieces lie on a fixed grid, so that two spans that overlap ask for the
    same ones. ``ValueError`` when the window is longer than ``MAX_DAYS``.
    """
    if (window.last - window.first).days >= MAX_DAYS:
        raise ValueError(f"more than {MAX_DAYS} days")
    first = window.first.toordinal() // PIECE_DAYS
    last = window.last.toordinal() // PIECE_DAYS
    highest = date.max.toordinal()
    return [
        Window(
            date.fromordinal(max(1, number * PIECE_DAYS)),
            date.fromordinal(min(highest, number * PIECE_DAYS + PIECE_DAYS - 1)),
        )
        for number in range(first, last + 1)
    ]


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        found = date.fromisoformat(value)
    except ValueError:
        return None
    return found if _is_real(found) else None


def _is_real(value: date) -> bool:
    """Whether a day or a moment can be meant, and calculated with."""
    return FIRST_YEAR <= value.year <= LAST_YEAR


def release_title(row: Mapping[str, Any]) -> str:
    """Name a release: ``Series S02E05 · Episode title``, or a movie's title.

    Silo gives an episode the title of its series. A season without known
    episodes has a row of its own, whose episode title is the season's name.
    """
    title = _text(row.get("title"))
    own = _text(row.get("episode_title"))
    season, episode = _number(row.get("season_number")), _number(row.get("episode_number"))
    if season is not None and episode is not None:
        title = f"{title} S{season:02d}E{episode:02d}".strip()
    elif season is not None and not own:
        title = f"{title} S{season:02d}".strip()
    return " · ".join(part for part in (title, own) if part)


def _release(row: Mapping[str, Any], day: Any) -> Release | None:
    title = release_title(row)
    if not title:
        return None
    start: date | datetime | None = parse_datetime(row.get("air_at"))
    if start is not None and _is_real(start):
        end: date | datetime = start + AIRING
    else:
        start = _date(row.get("local_air_date")) or _date(row.get("air_date")) or _date(day)
        if start is None:
            return None
        end = start + timedelta(days=1)
    badges = row.get("badges")
    known = {badge for badge in badges if isinstance(badge, str)} if _is_list(badges) else set()
    if row.get("watched") is True:
        known.add("watched")
    return Release(
        content_id=_text(row.get("content_id")),
        title=title,
        start=start,
        end=end,
        notes=tuple(word for word in WORDS if word in known),
    )


def _is_list(value: Any) -> bool:
    return isinstance(value, list)


def parse_releases(document: Any) -> list[Release]:
    """Read Silo's calendar. A row that names nothing or no day is left out."""
    days = document.get("events") if isinstance(document, Mapping) else None
    found: list[Release] = []
    for day in days if _is_list(days) else ():
        rows = day.get("items") if isinstance(day, Mapping) else None
        for row in rows if _is_list(rows) else ():
            if isinstance(row, Mapping) and (release := _release(row, day.get("date"))):
                found.append(release)
    return found


def between(
    releases: Iterable[Release], start: datetime, end: datetime, zone: tzinfo
) -> list[Release]:
    """Releases that overlap a span of time, in the order they come out."""
    found = []
    for release in releases:
        begins, ends = release.span(zone)
        if begins < end and ends > start:
            found.append((begins, release.title, release))
    found.sort(key=lambda item: item[:2])
    return [release for _, _, release in found]


def current(releases: Iterable[Release], now: datetime, zone: tzinfo) -> Release | None:
    """The release that is on now, or else the next one."""
    waiting = [
        (begins, release.title, release)
        for release in releases
        for begins, ends in (release.span(zone),)
        if ends > now
    ]
    return min(waiting, key=lambda item: item[:2])[2] if waiting else None


def describe(release: Release, words: Mapping[str, str]) -> str | None:
    """What else is known about a release, in words. None when nothing is."""
    return ", ".join(words[note] for note in release.notes if words.get(note)) or None
