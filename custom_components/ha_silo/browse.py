"""Read Silo's library as one profile, for the library card.

A reader belongs to one loaded config entry. It decides which of Silo's routes
answers a request and keeps the number of requests small: a list costs one or
two, however long it is, and never one per title. Only what is trending may take
some more, see ``MAX_ROWS``. ``shelf`` shapes what comes back. Nothing here
knows of Home Assistant.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
import hashlib
import json
from typing import Any, Final

from .api import SiloClient, SiloError
from .hub import Capability, SiloHub
from .shelf import (
    SIZES,
    Shelf,
    is_next_up,
    released_profiles,
    shape_detail,
    shape_episode,
    shape_item,
    shape_items,
    shape_library,
    shape_season,
)

RECENTLY_ADDED: Final = "recently_added"
CONTINUE_WATCHING: Final = "continue_watching"
NEXT_UP: Final = "next_up"
TRENDING: Final = "trending"
FAVORITES: Final = "favorites"
LIBRARY: Final = "library"
SEARCH: Final = "search"
SOURCES: Final = (
    RECENTLY_ADDED,
    CONTINUE_WATCHING,
    NEXT_UP,
    TRENDING,
    FAVORITES,
    LIBRARY,
    SEARCH,
)
#: Sources that a row of a page in Silo answers, with the types of the row, the
#: one to prefer first.
ROW_TYPES: Final[dict[str, tuple[str, ...]]] = {
    CONTINUE_WATCHING: ("continue_watching",),
    # Unless a server keeps them apart, Continue Watching holds both kinds.
    NEXT_UP: ("next_up", "continue_watching"),
    # What the world watches, before what is watched on the server itself.
    TRENDING: ("trending_discover", "trending_on_server"),
}
#: Rows that are read at most for one list.
MAX_ROWS: Final = 4
MEDIA_TYPES: Final = ("movie", "series", "episode")
FILTERS: Final = ("all", "unwatched", "watched")
#: Sort words of the card, and Silo's. Silo sorts by the rating of one source
#: and refuses a plain "rating".
SORTS: Final = {
    "added": "added_at",
    "title": "title",
    "year": "year",
    "rating": "rating_tmdb",
    "release": "release_date",
}
DEFAULT_LIMIT: Final = 20
MAX_LIMIT: Final = 100
MAX_CURSOR: Final = 8192

#: Seconds for which it is remembered what the server's build can do.
FEATURES_LIFE: Final = 3600.0
#: The same after the question failed.
FEATURES_RETRY: Final = 60.0
#: Seconds for which the profiles are taken as read. A PIN set in Silo closes
#: the profile to dashboards after this time at the latest.
PROFILES_LIFE: Final = 600.0


class CursorError(ValueError):
    """The cursor is not one of ours, or belongs to another request."""


@dataclass(frozen=True, slots=True)
class ItemsRequest:
    """What a card asks a list for. Values were checked before."""

    source: str
    library_id: str | None = None
    media_type: str | None = None
    watched: str = "all"
    sort: str = "added"
    descending: bool | None = None
    query: str | None = None
    limit: int = DEFAULT_LIMIT
    cursor: str | None = None

    @property
    def is_home(self) -> bool:
        """Whether a Home row answers it."""
        return self.source in ROW_TYPES

    def fingerprint(self, profile_id: str) -> str:
        """Tell apart what a cursor may not be moved between."""
        parts = [profile_id, self.source, self.library_id, self.media_type]
        if self.source == LIBRARY:
            parts += [self.watched, self.sort, self.descending]
        if self.source == SEARCH:
            parts.append(self.query)
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:12]


@dataclass(frozen=True, slots=True)
class Cursor:
    """Where a list goes on, and the page size and pictures it began with.

    Silo ties its cursors to both, so a page that follows repeats them whatever
    the card asks for by then.
    """

    limit: int
    poster_size: int
    #: Silo's own cursor, or the number of cards of a Home row already sent.
    position: str | int

    def encode(self, fingerprint: str) -> str:
        """Write the cursor as one opaque word."""
        values = [fingerprint, self.limit, self.poster_size, self.position]
        data = json.dumps(values, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(data).decode().rstrip("=")

    @classmethod
    def decode(cls, text: str, fingerprint: str) -> Cursor:
        """Read a cursor back. It has been in a browser, so nothing is trusted."""
        try:
            data = base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
            values = json.loads(data)
        except (binascii.Error, ValueError, RecursionError) as err:
            raise CursorError("the cursor cannot be read") from err
        if not isinstance(values, list) or len(values) != 4 or values[0] != fingerprint:
            raise CursorError("the cursor belongs to another request")
        _, limit, poster_size, position = values
        numbers = type(limit) is int and type(poster_size) is int
        if not numbers or not 1 <= limit <= MAX_LIMIT or poster_size not in SIZES:
            raise CursorError("the cursor cannot be read")
        if not (type(position) is int and position >= 0) and not (
            isinstance(position, str) and position
        ):
            raise CursorError("the cursor cannot be read")
        return cls(limit, poster_size, position)


def _belongs(row: Mapping[str, Any], request: ItemsRequest, section_type: str) -> bool:
    """Whether a card of a Home row is one of those a request asks for."""
    if request.source == NEXT_UP and section_type != "next_up" and not is_next_up(row):
        return False
    if request.media_type:
        return row.get("type") == request.media_type
    # What is popular on the server can be a book, too.
    return request.source != TRENDING or row.get("type") in MEDIA_TYPES


def catalog_params(request: ItemsRequest, *, episodes_in_search: bool = False) -> dict[str, Any]:
    """Query of ``GET /catalog`` for a request."""
    params: dict[str, Any] = {}
    kind = request.media_type
    if request.library_id:
        params["library_id"] = request.library_id
    if request.source == FAVORITES:
        # In the profile's own order.
        params["source"] = "favorites"
    elif kind is None and request.source == SEARCH:
        kind = "video_with_episodes" if episodes_in_search else "video"
    elif kind is None and not request.library_id:
        # Without a type and a library the catalog holds books, too.
        kind = "video"
    if kind:
        params["type"] = kind
    if request.source == RECENTLY_ADDED:
        params["sort"] = "-added_at"
    elif request.source == SEARCH:
        # In the order of relevance, which is what Silo does unasked.
        params["q"] = request.query
    elif request.source == LIBRARY:
        descending = request.descending
        if descending is None:
            descending = request.sort != "title"
        params["sort"] = f"{'-' if descending else ''}{SORTS[request.sort]}"
        if request.watched != "all":
            rule = {"field": "watched", "op": "is", "value": request.watched == "watched"}
            params["groups"] = json.dumps(
                [{"match": "all", "rules": [rule]}], separators=(",", ":")
            )
    return params


@dataclass(slots=True)
class _Features:
    """What a build of the server understands."""

    #: Query parameters that take a width, by the slot they are for.
    widths: dict[str, str] = field(default_factory=dict)
    episodes_in_search: bool = False


class LibraryReader:
    """Read titles as a profile of the account whose key browses the catalog."""

    def __init__(self, hub: SiloHub, clock: Callable[[], float]) -> None:
        """Bind the reader to a server."""
        self._hub = hub
        self._clock = clock
        self._features = _Features()
        self._features_until = float("-inf")
        self._profiles: list[dict[str, Any]] | None = None
        # The hub has only just read them.
        self._profiles_until = clock() + PROFILES_LIFE

    @property
    def _client(self) -> SiloClient:
        return self._hub.client(Capability.CATALOG)

    # ----------------------------------------------------------------- profiles

    async def latest_profiles(self, *, fresh: bool = False) -> list[dict[str, Any]] | None:
        """Profiles as the server last listed them, None when only the hub did.

        A failure keeps what is known: it does not say that a profile changed.
        ``fresh`` asks the server now.
        """
        if fresh or self._clock() >= self._profiles_until:
            self._profiles_until = self._clock() + PROFILES_LIFE
            try:
                self._profiles = await self._client.profiles()
            except SiloError:
                self._profiles_until = self._clock() + FEATURES_RETRY
        return self._profiles

    async def released(self, options: Mapping[str, Any]) -> set[str]:
        """Ids of the profiles whose library may be shown.

        Everybody who shows a library asks here, so that all follow one rule.
        """
        latest = await self.latest_profiles()
        access = self._hub.access(Capability.CATALOG)
        return released_profiles(options, access.profiles, latest, account=access.account_id)

    # ----------------------------------------------------------------- features

    async def _known_features(self, profile_id: str) -> _Features:
        """What the server can do. One that does not say so can do the least."""
        if self._clock() < self._features_until:
            return self._features
        features, life = _Features(), FEATURES_LIFE
        try:
            images = await self._client.image_capabilities(profile_id)
            search = await self._client.search_capabilities(profile_id)
        except SiloError:
            features, life = self._features, FEATURES_RETRY
        else:
            slots = images.get("slot_width_params")
            for slot in ("poster", "backdrop", "still"):
                # Silo refuses a parameter it does not know. The name is
                # compared, so no other parameter can be smuggled in.
                if isinstance(slots, Mapping) and slots.get(slot) == f"{slot}_width":
                    features.widths[slot] = f"{slot}_width"
            features.episodes_in_search = search.get("video_with_episodes_scope") is True
        self._features = features
        self._features_until = self._clock() + life
        return features

    async def _widths(self, profile_id: str, **sizes: int) -> dict[str, int]:
        known = (await self._known_features(profile_id)).widths
        return {known[slot]: size for slot, size in sizes.items() if slot in known}

    # ------------------------------------------------------------------- titles

    async def libraries(self, profile_id: str) -> list[dict[str, Any]]:
        """Libraries the profile may open."""
        rows = await self._client.user_libraries(profile_id)
        return [library for library in map(shape_library, rows) if library]

    async def read_item(
        self, profile_id: str, content_id: str, *, poster_size: int, backdrop_size: int
    ) -> dict[str, Any]:
        """Silo's own description of one title, as the profile sees it."""
        widths = await self._widths(
            profile_id, poster=poster_size, backdrop=backdrop_size, still=backdrop_size
        )
        return await self._client.catalog_item(profile_id, content_id, **widths)

    async def item(self, profile_id: str, content_id: str, shelf: Shelf) -> dict[str, Any]:
        """One title in detail, a series with its seasons."""
        row = await self.read_item(
            profile_id,
            content_id,
            poster_size=shelf.poster_size,
            backdrop_size=shelf.backdrop_size,
        )
        answer: dict[str, Any] = {"item": shape_detail(row, shelf)}
        if answer["item"].get("media_type") == "series":
            widths = await self._widths(profile_id, poster=shelf.poster_size)
            rows = await self._client.series_seasons(profile_id, content_id, **widths)
            seasons = [season for season in (shape_season(row, shelf) for row in rows) if season]
            if seasons:
                answer["seasons"] = seasons
        return answer

    async def episodes(
        self, profile_id: str, series_id: str, season_number: int, shelf: Shelf
    ) -> list[dict[str, Any]]:
        """Episodes of a season, in Silo's order."""
        widths = await self._widths(profile_id, still=shelf.backdrop_size)
        rows = await self._client.season_episodes(profile_id, series_id, season_number, **widths)
        return [item for item in (shape_episode(row, series_id, shelf) for row in rows) if item]

    async def items(self, profile_id: str, request: ItemsRequest, shelf: Shelf) -> dict[str, Any]:
        """One page of a list."""
        fingerprint = request.fingerprint(profile_id)
        if request.cursor is None:
            start = Cursor(request.limit, shelf.poster_size, 0)
        else:
            start = Cursor.decode(request.cursor, fingerprint)
            if isinstance(start.position, int) is not request.is_home:
                raise CursorError("the cursor belongs to another request")
            shelf = replace(shelf, poster_size=start.poster_size)
        widths = await self._widths(
            profile_id,
            poster=shelf.poster_size,
            backdrop=shelf.backdrop_size,
            still=shelf.backdrop_size,
        )
        if request.is_home:
            page = await self._home_page(profile_id, request, start, widths, shelf)
        else:
            page = await self._catalog_page(profile_id, request, start, widths, shelf)
        items, position, total, exact = page
        following = Cursor(start.limit, start.poster_size, position) if position else None
        return {
            "items": items,
            "next_cursor": following.encode(fingerprint) if following else None,
            "total": total,
            "total_exact": exact,
        }

    async def _catalog_page(
        self,
        profile_id: str,
        request: ItemsRequest,
        start: Cursor,
        widths: Mapping[str, int],
        shelf: Shelf,
    ) -> tuple[list[dict[str, Any]], str | None, int | None, bool]:
        features = await self._known_features(profile_id)
        params = catalog_params(request, episodes_in_search=features.episodes_in_search)
        params |= widths
        params["limit"] = start.limit
        if isinstance(start.position, str):
            params["cursor"] = start.position
        data = await self._client.catalog(profile_id, **params)
        rows = data.get("items")
        rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
        page = data.get("page")
        position = None
        if isinstance(page, dict) and page.get("has_more") is True:
            position = page.get("next_cursor")
        total = data.get("total")
        known = type(total) is int
        return (
            shape_items(rows, shelf),
            position if isinstance(position, str) and position else None,
            total if known else None,
            known and data.get("total_exact") is True,
        )

    async def _home_page(
        self,
        profile_id: str,
        request: ItemsRequest,
        start: Cursor,
        widths: Mapping[str, int],
        shelf: Shelf,
    ) -> tuple[list[dict[str, Any]], int | None, int | None, bool]:
        """Cut a page out of a Home row, which Silo only gives as a whole."""
        rows = await self._home_cards(profile_id, request, widths)
        offset = int(start.position)
        end = offset + start.limit
        items = []
        for row in rows[offset:end]:
            item = shape_item(row, shelf)
            if not item:
                continue
            if request.source != TRENDING:
                item["next_up"] = request.source == NEXT_UP or is_next_up(row)
            items.append(item)
        return items, end if end < len(rows) else None, len(rows), True

    async def _home_cards(
        self, profile_id: str, request: ItemsRequest, widths: Mapping[str, int]
    ) -> list[dict[str, Any]]:
        """Cards of the row that answers a request. No such row means no cards."""
        client, library_id = self._client, request.library_id
        layout = (
            await client.library_layout(profile_id, library_id)
            if library_id
            else await client.home_layout(profile_id)
        )
        # Never by id or title: both are the administrator's to change.
        sections = [
            (kind, section["id"])
            for kind in ROW_TYPES[request.source]
            for section in layout
            if section.get("section_type") == kind
            and isinstance(section.get("id"), str)
            and section["id"]
        ]
        # A page may have one trending row for movies and another for series, so
        # the first with something to show is taken. Everywhere else it is the
        # first: what is listened to or read has a row of the same type.
        for kind, section_id in sections[: MAX_ROWS if request.source == TRENDING else 1]:
            section = (
                await client.library_section_items(profile_id, library_id, section_id, **widths)
                if library_id
                else await client.home_section_items(profile_id, section_id, **widths)
            )
            cards = section.get("items")
            rows = [
                row
                for row in (cards if isinstance(cards, list) else ())
                if isinstance(row, dict) and _belongs(row, request, kind)
            ]
            if rows:
                return rows
        return []
