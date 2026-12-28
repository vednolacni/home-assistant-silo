"""Decide which catalog changes are news.

New and removed items are heard of in two ways: the ``catalog`` channel of the
events socket names ids, and the lists of the newest items show what arrived
while nobody was listening. Both feed one ``CatalogNews``, which looks the ids up
before it announces anything, because neither source says "new" by itself: an
item is "added" when it enters a second library and "removed" when it leaves one
of two. Time, server reads and the event sink are passed in, and this module
does not import Home Assistant.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Any, Final

from .api import (
    MAX_CATALOG_IDS,
    SiloApiError,
    SiloAuthError,
    SiloClient,
    SiloConnectionError,
    SiloError,
    SiloNotFoundError,
    SiloPermissionError,
    SiloRateLimitError,
    SiloUnavailableError,
)
from .const import (
    EVENT_LIBRARY_ITEM_ADDED,
    EVENT_LIBRARY_ITEM_REMOVED,
    EVENT_LIBRARY_ITEMS_ADDED,
    EVENT_LIBRARY_ITEMS_REMOVED,
    LATEST_COUNT,
    LIBRARY_EVENT_LIMIT,
)
from .models import SiloLibrary, parse_datetime

_LOGGER = logging.getLogger(__name__)

OVERVIEW_LIMIT: Final = 300
ANNOUNCED_KINDS: Final = ("movie", "episode")
#: Newest items read per announced kind, to catch up on what was missed.
CATCH_UP_COUNT: Final = 50
#: Ids named in a summary event.
SUMMARY_IDS: Final = 50
#: Items of a summary that are read to learn whether the acting profile sees
#: them. This bounds the reads, however much an import brings.
SUMMARY_CHECKS: Final = 20

#: An item first seen longer ago than this is not new, whatever changed.
RECENT: Final = timedelta(hours=24)
#: Ids are looked up and remembered as long as they could still be news.
MEMORY_SECONDS: Final = RECENT.total_seconds()
#: An unmatched file is announced only when no match replaced its id by then.
LOCAL_HOLD: Final = 600.0
#: An item is announced as removed only when it stayed away this long. A
#: replaced file is gone for a moment as well.
DEPARTURE_WAIT: Final = 600.0
#: Wait after a lookup that failed for a reason that may pass.
RETRY_DELAY: Final = 60.0
#: Failed reads of an item's details before it is given up. What the acting
#: profile was not seen to see is not announced.
MAX_DETAIL_TRIES: Final = 3

#: Ids of files that no metadata provider was matched to yet.
LOCAL_PREFIX: Final = "local-"

#: Failures that say nothing about the ids that were asked for.
_PASSING: Final = (
    SiloAuthError,
    SiloConnectionError,
    SiloRateLimitError,
    SiloUnavailableError,
)

EventSink = Callable[[str, dict[str, Any]], None]
#: Rows of the administrator listing for at most ``MAX_CATALOG_IDS`` ids.
Listing = Callable[[Sequence[str]], Awaitable[Iterable[Mapping[str, Any]]]]
#: One item as the acting profile sees it.
Detail = Callable[[str], Awaitable[Mapping[str, Any]]]


# ------------------------------------------------------------------------ cards


def catalog_card(item: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the small, stable part of a catalog item.

    Artwork links are left out on purpose: they are signed and expire. The kind
    of the item is called ``media_type``, because ``type`` is the event type in
    an event.

    A list names the day an episode airs ``release_date``, the details of the
    same episode ``air_date``. A card calls it ``air_date`` either way.
    """
    keys = (
        "content_id",
        "title",
        "media_type",
        "year",
        "added_at",
        "series_id",
        "series_title",
        "season_number",
        "episode_number",
        "episode_labels",
        "air_date",
        "genres",
        "runtime",
        "content_rating",
        "rating_tmdb",
        "rating_imdb",
        "overview",
    )
    values = {**item, "media_type": _kind(item)}
    if values["media_type"] == "episode" and not values.get("air_date"):
        values["air_date"] = values.get("release_date")
    card = {key: values[key] for key in keys if values.get(key) not in (None, "", [])}
    overview = card.get("overview")
    if isinstance(overview, str) and len(overview) > OVERVIEW_LIMIT:
        card["overview"] = overview[: OVERVIEW_LIMIT - 1].rstrip() + "…"
    return card


def _kind(item: Mapping[str, Any]) -> Any:
    """Kind of an API row (``type``) or of a card (``media_type``)."""
    return item.get("type") or item.get("media_type")


def card_title(card: Mapping[str, Any]) -> str | None:
    """Title of a card, with series and episode numbers for an episode.

    Some series are numbered only to sort them. Their episodes are told apart
    by the air date instead.
    """
    title = card.get("title")
    series = card.get("series_title")
    if not series:
        return str(title) if title else None
    season, episode = card.get("season_number"), card.get("episode_number")
    label = ""
    if card.get("episode_labels") == "air_date" and card.get("air_date"):
        label = f" {card['air_date']}"
    elif isinstance(season, int) and isinstance(episode, int):
        label = f" S{season:02d}E{episode:02d}"
    if title and title != series:
        return f"{series}{label} - {title}"
    return f"{series}{label}"


# ----------------------------------------------------------------- periodic read


@dataclass(slots=True)
class SiloLibraryData:
    """Catalog totals and the newest items."""

    libraries: list[SiloLibrary] = field(default_factory=list)
    totals: dict[str, int | None] = field(default_factory=dict)
    latest: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


@dataclass(slots=True)
class LibraryReading:
    """One read of the catalog."""

    data: SiloLibraryData = field(default_factory=SiloLibraryData)
    #: Cards of the newest items, for catching up. Holds a kind only when its
    #: list could be read.
    newest: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


async def read_library(client: SiloClient, profile_id: str) -> LibraryReading:
    """Read the totals and the newest items as a profile sees them."""
    reading = LibraryReading()
    data = reading.data
    data.libraries = [SiloLibrary.from_api(row) for row in await client.user_libraries(profile_id)]
    refused: SiloApiError | None = None
    # Of the series only the total is used.
    for kind, limit in (("movie", CATCH_UP_COUNT), ("series", 1), ("episode", CATCH_UP_COUNT)):
        try:
            document = await client.catalog(profile_id, type=kind, sort="-added_at", limit=limit)
        except SiloAuthError:
            raise
        except SiloApiError as err:
            # One kind this server build does not list must not hide the others.
            refused = err
            _LOGGER.debug("Reading the newest Silo %s items failed: %s", kind, err)
            continue
        total = document.get("total")
        data.totals[kind] = (
            total if isinstance(total, int) and not isinstance(total, bool) else None
        )
        if kind in ANNOUNCED_KINDS:
            cards = [
                catalog_card(item)
                for item in document.get("items") or []
                if isinstance(item, Mapping)
            ]
            reading.newest[kind] = cards
            data.latest[kind] = cards[:LATEST_COUNT]
    if refused is not None and not data.totals:
        raise refused
    return reading


# ------------------------------------------------------------------------- news


def _is_local(content_id: str) -> bool:
    return content_id.startswith(LOCAL_PREFIX)


def _file_ids(row: Mapping[str, Any]) -> frozenset[str]:
    """Ids of the files an item consists of."""
    versions = row.get("versions")
    return frozenset(
        str(version["file_id"])
        for version in (versions if isinstance(versions, list) else ())
        if isinstance(version, Mapping) and version.get("file_id")
    )


# Compared by identity: a repeated frame replaces the entry, which tells a flush
# that its answer is older than the last word on the item.
@dataclass(slots=True, eq=False)
class _Arrival:
    since: float
    #: The item as a list of the newest items showed it.
    card: dict[str, Any] | None = None
    tries: int = 0


@dataclass(slots=True, eq=False)
class _Departure:
    since: float


@dataclass(slots=True)
class _Lookup:
    """What the server answered about a set of ids."""

    #: Ids that were answered for. One without a row is not in the catalog.
    answered: set[str] = field(default_factory=set)
    rows: dict[str, Mapping[str, Any]] = field(default_factory=dict)
    #: The rows come from item details, so those need not be read again.
    detailed: set[str] = field(default_factory=set)
    #: The key may not use the listing, or this server has none.
    refused: bool = False


class CatalogNews:
    """The gate every library event goes through."""

    def __init__(self, emit: EventSink) -> None:
        """Start without any knowledge of the catalog."""
        self._emit = emit
        self._lock = asyncio.Lock()
        self._arrivals: dict[str, _Arrival] = {}
        self._departures: dict[str, _Departure] = {}
        # Ids that must not be announced (again), with the time they were noted.
        # One is forgotten when its removal was confirmed, or once it is too
        # old to pass as new anyway.
        self._known: dict[str, datetime] = {}
        # Files of the known unmatched items: they recognize the same item
        # under the id its match gives it.
        self._local_files: dict[str, frozenset[str]] = {}
        # Known unmatched items whose files were not read yet.
        self._unlearned: set[str] = set()
        # Per kind that was read once: what is not newer than this was there
        # before, listed or not.
        self._floors: dict[str, datetime | None] = {}
        self._retry_at: float | None = None

    # ---------------------------------------------------------------- input

    def note_change(self, content_id: str, change: str, now: float) -> None:
        """Queue what a ``catalog.item.changed`` frame names."""
        if change == "added":
            queued = self._arrivals.get(content_id)
            self._arrivals[content_id] = (
                _Arrival(now) if queued is None else _Arrival(queued.since, queued.card)
            )
        elif change == "removed":
            self._departures[content_id] = _Departure(now)

    def note_newest(
        self, kind: str, cards: Sequence[Mapping[str, Any]], now: float, utcnow: datetime
    ) -> None:
        """Queue what is new in a list of the newest items of one kind.

        The first list of a kind only tells what is there already.
        """
        listed: list[tuple[str, datetime, Mapping[str, Any]]] = []
        for card in cards:
            content_id, added_at = card.get("content_id"), parse_datetime(card.get("added_at"))
            if isinstance(content_id, str) and content_id and added_at is not None:
                listed.append((content_id, added_at, card))
        if kind not in self._floors:
            full = len(cards) >= CATCH_UP_COUNT and listed
            self._floors[kind] = min(added_at for _, added_at, _ in listed) if full else None
            for content_id, added_at, _ in listed:
                if content_id in self._arrivals or utcnow - added_at > RECENT:
                    continue
                self._note_known(content_id, added_at, utcnow)
                if _is_local(content_id):
                    self._unlearned.add(content_id)
            return
        floor = self._floors[kind]
        for content_id, added_at, card in listed:
            if (
                content_id in self._known
                or utcnow - added_at > RECENT
                or (floor is not None and added_at <= floor)
            ):
                continue
            queued = self._arrivals.setdefault(content_id, _Arrival(now))
            queued.card = dict(card)

    # --------------------------------------------------------------- timing

    def next_delay(self, now: float) -> float | None:
        """Seconds until a flush has something to do, None when nothing waits."""
        delays = [
            self._ready_at(content_id, arrival) for content_id, arrival in self._arrivals.items()
        ]
        delays.extend(entry.since + DEPARTURE_WAIT for entry in self._departures.values())
        if self._unlearned:
            delays.append(now)
        if not delays:
            return None
        return max(0.0, max(min(delays), self._retry_at or now) - now)

    @staticmethod
    def _ready_at(content_id: str, arrival: _Arrival) -> float:
        return arrival.since + (LOCAL_HOLD if _is_local(content_id) else 0.0)

    # ---------------------------------------------------------------- flush

    async def flush(
        self,
        *,
        listing: Listing | None,
        detail: Detail | None,
        clock: Callable[[], float],
        utcnow: Callable[[], datetime],
    ) -> int:
        """Look up what is due and announce the news. Returns the events sent.

        ``listing`` is None when no key can open the socket, ``detail`` when no
        profile can browse. Changes may be noted while a flush is under way.
        """
        async with self._lock:
            self._retry_at = None
            now = clock()
            self._forget_old(now, utcnow())
            arrivals = {
                content_id: arrival
                for content_id, arrival in self._arrivals.items()
                if self._ready_at(content_id, arrival) <= now
            }
            departures = {
                content_id: departure
                for content_id, departure in self._departures.items()
                if departure.since + DEPARTURE_WAIT <= now
            }
            ids = list(dict.fromkeys((*arrivals, *departures, *self._unlearned)))
            if not ids:
                return 0
            found = await self._look_up(ids, listing, clock)
            if found.refused:
                await self._look_up_details(found, arrivals, detail, clock)
            self._learn(found)
            sent = self._announce_removed(arrivals, departures, found)
            news = self._select_news(arrivals, found, utcnow())
            if (
                len(news) > LIBRARY_EVENT_LIMIT
                and detail is not None
                and not await self._check_visible(news, found, detail, clock)
            ):
                return sent
            if len(news) > LIBRARY_EVENT_LIMIT:
                return sent + self._announce_summary(news, found, detail is None, utcnow())
            return sent + await self._announce_added(news, found, detail, clock, utcnow)

    def _forget_old(self, now: float, utcnow: datetime) -> None:
        """Drop what can no longer be news, so nothing grows without end."""
        for queue in (self._arrivals, self._departures):
            for content_id in [
                key for key, entry in queue.items() if now - entry.since > MEMORY_SECONDS
            ]:
                del queue[content_id]
        for content_id in [key for key, noted in self._known.items() if utcnow - noted > RECENT]:
            self._forget(content_id)

    def _note_known(self, content_id: str, added_at: datetime | None, utcnow: datetime) -> None:
        # The server's clock may run ahead of this one. The id has to be
        # remembered for as long as the item looks new here.
        self._known[content_id] = max(added_at, utcnow) if added_at is not None else utcnow

    def _forget(self, content_id: str) -> None:
        self._known.pop(content_id, None)
        self._local_files.pop(content_id, None)
        self._unlearned.discard(content_id)

    async def _look_up(
        self, ids: Sequence[str], listing: Listing | None, clock: Callable[[], float]
    ) -> _Lookup:
        """Ask the administrator listing, which knows all libraries."""
        found = _Lookup(refused=listing is None)
        if listing is None:
            return found
        for start in range(0, len(ids), MAX_CATALOG_IDS):
            chunk = ids[start : start + MAX_CATALOG_IDS]
            try:
                rows = await listing(chunk)
            except _PASSING as err:
                _LOGGER.debug("Looking up changed Silo items failed: %s", err)
                self._retry_at = clock() + RETRY_DELAY
                break
            except SiloError as err:
                _LOGGER.debug("Silo does not look up changed items: %s", err)
                found.refused = True
                break
            found.answered.update(chunk)
            for row in rows:
                if row.get("content_id"):
                    found.rows[str(row["content_id"])] = row
        return found

    async def _look_up_details(
        self,
        found: _Lookup,
        arrivals: Mapping[str, _Arrival],
        detail: Detail | None,
        clock: Callable[[], float],
    ) -> None:
        """Without the listing, ask for the items whose identity is in question.

        Those are unmatched items, which may have been matched since they were
        listed, and, when unmatched ones are known, new items that may be them.
        """
        questioned = [
            content_id
            for content_id, arrival in arrivals.items()
            if arrival.card is not None
            and content_id not in found.answered
            and (_is_local(content_id) or self._local_files or self._unlearned)
        ]
        # Learn first: the answer decides about the arrivals.
        unlearned = [key for key in self._unlearned if key not in found.answered]
        for content_id in (*unlearned, *questioned):
            if detail is None:
                return
            try:
                row = await detail(content_id)
            except (SiloNotFoundError, SiloPermissionError):
                found.answered.add(content_id)
            except _PASSING as err:
                _LOGGER.debug("Reading Silo item %s failed: %s", content_id, err)
                self._retry_at = clock() + RETRY_DELAY
                # Not refused after all, so the arrivals wait for an answer.
                found.refused = False
                return
            except SiloError:
                continue
            else:
                found.answered.add(content_id)
                found.detailed.add(content_id)
                found.rows[content_id] = row

    def _learn(self, found: _Lookup) -> None:
        """Note which files the known unmatched items consist of."""
        for content_id in list(self._unlearned):
            row = found.rows.get(content_id)
            if row is not None:
                self._local_files[content_id] = _file_ids(row)
            if content_id in found.answered or found.refused:
                self._unlearned.discard(content_id)

    def _announce_removed(
        self,
        arrivals: Mapping[str, _Arrival],
        departures: Mapping[str, _Departure],
        found: _Lookup,
    ) -> int:
        removed: list[str] = []
        for content_id, departure in departures.items():
            if self._departures.get(content_id) is not departure:
                continue  # it left again; the wait starts over
            if content_id not in found.answered:
                if found.refused:
                    del self._departures[content_id]
                continue
            if content_id not in found.rows:
                if self._arrivals.get(content_id) is not arrivals.get(content_id):
                    continue  # it came back after the listing was read
                # An unmatched item most likely went on under its final id, by
                # which it still has to be recognized. That is no removal.
                if not _is_local(content_id):
                    self._forget(content_id)
                    removed.append(content_id)
            del self._departures[content_id]
        if len(removed) > LIBRARY_EVENT_LIMIT:
            self._emit(
                EVENT_LIBRARY_ITEMS_REMOVED,
                {"count": len(removed), "content_ids": removed[:SUMMARY_IDS]},
            )
            return 1
        for content_id in removed:
            self._emit(EVENT_LIBRARY_ITEM_REMOVED, {"content_id": content_id})
        return len(removed)

    def _select_news(
        self, arrivals: Mapping[str, _Arrival], found: _Lookup, utcnow: datetime
    ) -> dict[str, tuple[_Arrival, Mapping[str, Any]]]:
        """Pick the arrivals to announce and drop those that are none."""
        news: dict[str, tuple[_Arrival, Mapping[str, Any]]] = {}
        for content_id, arrival in arrivals.items():
            row: Mapping[str, Any] | None
            if content_id in found.answered:
                row = found.rows.get(content_id)
            elif found.refused:
                row = arrival.card
            else:
                continue  # stays for the next flush
            if row is None:
                # Gone again, or heard of on the socket only by a key that may
                # not look it up. The lists of the newest items show the latter.
                self._drop_arrival(content_id, arrival)
            elif not self._is_new(content_id, row, utcnow):
                self._drop_arrival(content_id, arrival)
            elif self._is_match_of_known(row):
                self._note_known(content_id, parse_datetime(row.get("added_at")), utcnow)
                self._drop_arrival(content_id, arrival)
            else:
                news[content_id] = (arrival, row)
        return news

    def _is_new(self, content_id: str, row: Mapping[str, Any], utcnow: datetime) -> bool:
        added_at = parse_datetime(row.get("added_at"))
        return (
            content_id not in self._known
            and _kind(row) in ANNOUNCED_KINDS
            and added_at is not None
            and utcnow - added_at <= RECENT
        )

    def _is_match_of_known(self, row: Mapping[str, Any]) -> bool:
        """Whether an item is a known unmatched one under its final id."""
        files = _file_ids(row)
        return any(files & known for known in self._local_files.values())

    def _drop_arrival(self, content_id: str, arrival: _Arrival) -> None:
        if self._arrivals.get(content_id) is arrival:
            del self._arrivals[content_id]

    def _mark_announced(
        self, content_id: str, arrival: _Arrival, row: Mapping[str, Any], utcnow: datetime
    ) -> None:
        self._note_known(content_id, parse_datetime(row.get("added_at")), utcnow)
        if _is_local(content_id):
            self._local_files[content_id] = _file_ids(row)
        self._drop_arrival(content_id, arrival)

    async def _check_visible(
        self,
        news: dict[str, tuple[_Arrival, Mapping[str, Any]]],
        found: _Lookup,
        detail: Detail,
        clock: Callable[[], float],
    ) -> bool:
        """Drop what the acting profile cannot see from a batch.

        The administrator listing knows every library. The lists of the newest
        items vouch for what they showed to the profile; of the rest only the
        newest few are read. False when the batch has to wait for an answer.
        """
        unchecked = [key for key in news if not self._is_seen(key, news[key][0], found)]
        unchecked.sort(key=lambda key: str(news[key][1].get("added_at")), reverse=True)
        for content_id in unchecked[:SUMMARY_CHECKS]:
            arrival, _ = news[content_id]
            try:
                arrival.card = catalog_card(await detail(content_id))
            except (SiloNotFoundError, SiloPermissionError):
                self._drop_arrival(content_id, arrival)
                del news[content_id]
            except SiloError as err:
                _LOGGER.debug("Reading new Silo item %s failed: %s", content_id, err)
                arrival.tries += 1
                if arrival.tries < MAX_DETAIL_TRIES:
                    self._retry_at = clock() + RETRY_DELAY
                    return False
                return True  # go on with what is known by now
        return True

    @staticmethod
    def _is_seen(content_id: str, arrival: _Arrival, found: _Lookup) -> bool:
        """Whether the item was read as the acting profile."""
        return arrival.card is not None or content_id in found.detailed

    def _announce_summary(
        self,
        news: Mapping[str, tuple[_Arrival, Mapping[str, Any]]],
        found: _Lookup,
        everything: bool,
        utcnow: datetime,
    ) -> int:
        """Announce a batch in one event. Returns the events sent.

        Named are only items the acting profile was seen to see, or all of them
        when there is no such profile. The count takes in what was not checked.
        """
        named = [
            content_id
            for content_id, (arrival, _) in news.items()
            if everything or self._is_seen(content_id, arrival, found)
        ]
        if not named:
            for content_id, (arrival, _) in news.items():
                self._drop_arrival(content_id, arrival)
            return 0
        for content_id, (arrival, row) in news.items():
            self._mark_announced(content_id, arrival, row, utcnow)
        self._emit(
            EVENT_LIBRARY_ITEMS_ADDED,
            {"count": len(news), "content_ids": named[:SUMMARY_IDS]},
        )
        return 1

    async def _announce_added(
        self,
        news: Mapping[str, tuple[_Arrival, Mapping[str, Any]]],
        found: _Lookup,
        detail: Detail | None,
        clock: Callable[[], float],
        utcnow: Callable[[], datetime],
    ) -> int:
        """Announce items one by one, with what the acting profile sees of them."""
        sent = 0
        for content_id, (arrival, row) in news.items():
            if arrival.card is not None:
                # The list of the newest items showed it to the profile already.
                row = {**row, **arrival.card}
            elif detail is not None and content_id not in found.detailed:
                try:
                    row = {**row, **await detail(content_id)}
                except (SiloNotFoundError, SiloPermissionError):
                    # The acting profile may not be allowed to see the item.
                    self._drop_arrival(content_id, arrival)
                    continue
                except SiloError as err:
                    _LOGGER.debug("Reading new Silo item %s failed: %s", content_id, err)
                    arrival.tries += 1
                    if arrival.tries >= MAX_DETAIL_TRIES:
                        # Only the administrator listing vouches for it, and
                        # that also knows what the profile may not see.
                        self._drop_arrival(content_id, arrival)
                        continue
                    self._retry_at = clock() + RETRY_DELAY
                    if isinstance(err, SiloUnavailableError):
                        continue
                    break  # the other items would meet the same
            self._emit(EVENT_LIBRARY_ITEM_ADDED, catalog_card(row))
            self._mark_announced(content_id, arrival, row, utcnow())
            sent += 1
        return sent
