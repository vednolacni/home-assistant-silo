"""Fetch and keep the pictures of titles.

Silo's links to artwork are signed, expire, and may lead to another host, so
they never leave this module. A picture is asked for by a ``PictureRef``, which
holds ids and a size only. Who asks does not matter: the view for the library
card is one user, and nothing here depends on it or on Home Assistant.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import logging
from typing import Any, Final

from .api import SiloApiError, SiloError, SiloNotFoundError
from .shelf import KINDS, SIZES, Art, find_art, is_id

_LOGGER = logging.getLogger(__name__)

#: Bytes of pictures kept in memory for one server.
CACHE_BYTES: Final = 24 * 1024 * 1024
#: One picture may fill at most this part of the cache.
CACHE_SHARE: Final = 4
#: Links remembered for one server.
MAX_LINKS: Final = 5000
#: Pictures read from Silo at the same time.
PARALLEL_READS: Final = 6
#: Seconds for which a picture that is gone is not asked for again.
MISSING_LIFE: Final = 60.0
MAX_MISSING: Final = 1000
#: What a browser may be handed. SVG is left out: it can hold scripts.
CONTENT_TYPES: Final = frozenset(
    {"image/avif", "image/gif", "image/jpeg", "image/png", "image/webp"}
)
#: Answers to a link that a newer link may turn into a picture. Silo's own say
#: 404, those of a storage service 403.
_EXPIRED: Final = frozenset({400, 401, 403, 404, 410})
_TOKEN_LENGTH: Final = 12
#: For a caller that knows a title but not its picture: whichever it has.
ANY_TOKEN: Final = "0" * _TOKEN_LENGTH


@dataclass(frozen=True, slots=True)
class PictureRef:
    """Names one picture in one size as one profile may see it."""

    profile_id: str
    content_id: str
    kind: str
    size: int
    #: ``Art.token``. It changes when Silo has another picture for the title.
    token: str

    @property
    def is_valid(self) -> bool:
        """Whether the parts look like what this integration hands out."""
        return (
            is_id(self.profile_id)
            and is_id(self.content_id)
            and self.kind in KINDS
            and self.size in SIZES
            and len(self.token) == _TOKEN_LENGTH
            and self.token.isascii()
            and self.token.isalnum()
        )


@dataclass(frozen=True, slots=True)
class Picture:
    """A picture as it was read."""

    data: bytes
    content_type: str


#: Read a title as a profile, with pictures of the reference's size.
type ReadTitle = Callable[[PictureRef], Awaitable[dict[str, Any]]]
#: Download what a link of Silo's leads to.
type FetchLink = Callable[[str], Awaitable[tuple[bytes, str] | None]]


class PictureStore:
    """Pictures of one server: recent ones in memory, the others from Silo."""

    def __init__(
        self,
        fetch_link: FetchLink,
        read_title: ReadTitle,
        clock: Callable[[], float],
        *,
        max_bytes: int = CACHE_BYTES,
    ) -> None:
        """Start empty."""
        self._fetch_link = fetch_link
        self._read_title = read_title
        self._clock = clock
        self._max_bytes = max_bytes
        self._cache: OrderedDict[PictureRef, Picture] = OrderedDict()
        self._links: OrderedDict[PictureRef, Art] = OrderedDict()
        self._missing: OrderedDict[PictureRef, float] = OrderedDict()
        self._running: dict[PictureRef, asyncio.Task[Picture]] = {}
        self._reads = asyncio.Semaphore(PARALLEL_READS)
        # Reading a title counts against the key's request budget, a picture
        # does not. One at a time leaves room for everything else.
        self._renewals = asyncio.Lock()
        self._closed = False
        #: Bytes the cache holds now.
        self.cached_bytes = 0

    def remember(self, ref: PictureRef, art: Art) -> None:
        """Note the newest link to a picture."""
        self._links[ref] = art
        self._links.move_to_end(ref)
        while len(self._links) > MAX_LINKS:
            self._links.popitem(last=False)
        # Silo has just named it, so it is worth another try.
        self._missing.pop(ref, None)

    async def fetch(self, ref: PictureRef) -> Picture:
        """Return a picture. Raises ``SiloError`` when there is none to be had."""
        cached = self._cache.get(ref)
        if cached is not None:
            self._cache.move_to_end(ref)
            return cached
        if self._closed or not ref.is_valid or self._missing.get(ref, 0.0) > self._clock():
            raise SiloNotFoundError(404)
        task = self._running.get(ref)
        if task is None:
            task = asyncio.create_task(self._load(ref), name="silomatic picture")
            self._running[ref] = task
            task.add_done_callback(lambda done: self._finished(ref, done))
        # Others may wait for the same picture, so one who leaves stops nothing.
        return await asyncio.shield(task)

    def _finished(self, ref: PictureRef, task: asyncio.Task[Picture]) -> None:
        self._running.pop(ref, None)
        if not task.cancelled():
            # Everybody who waited may be gone; the error is not unexpected.
            task.exception()

    async def _load(self, ref: PictureRef) -> Picture:
        try:
            picture = await self._read(ref)
        except SiloNotFoundError:
            self._missing[ref] = self._clock() + MISSING_LIFE
            while len(self._missing) > MAX_MISSING:
                self._missing.popitem(last=False)
            raise
        self._keep(ref, picture)
        return picture

    async def _read(self, ref: PictureRef) -> Picture:
        art = self._links.get(ref)
        if art is not None:
            try:
                return await self._download(art)
            except SiloApiError as err:
                if err.status not in _EXPIRED:
                    raise
                _LOGGER.debug("A link to artwork no longer works (%s)", err.status)
        return await self._download(await self._renew(ref, art))

    async def _renew(self, ref: PictureRef, old: Art | None) -> Art:
        """Get a new link by reading the title again."""
        async with self._renewals:
            newer = self._links.get(ref)
            if newer is not None and newer is not old:
                # A list was read while this waited.
                return newer
            row = await self._read_title(ref)
        still_allowed = old is not None and old.is_still is not False
        art = find_art(row, ref.kind, ref.token, still_allowed=still_allowed)
        if art is None:
            raise SiloNotFoundError(404)
        self.remember(ref, art)
        return art

    async def _download(self, art: Art) -> Picture:
        async with self._reads:
            answer = await self._fetch_link(art.link)
        if answer is None:
            raise SiloNotFoundError(404)
        data, content_type = answer
        content_type = content_type.lower()
        if not data or content_type not in CONTENT_TYPES:
            raise SiloNotFoundError(404)
        return Picture(data, content_type)

    def _keep(self, ref: PictureRef, picture: Picture) -> None:
        size = len(picture.data)
        if self._closed or size > self._max_bytes // CACHE_SHARE:
            return
        self._cache[ref] = picture
        self.cached_bytes += size
        while self.cached_bytes > self._max_bytes:
            _, oldest = self._cache.popitem(last=False)
            self.cached_bytes -= len(oldest.data)

    async def close(self) -> None:
        """Stop reading and forget everything."""
        self._closed = True
        tasks = list(self._running.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._cache.clear()
        self._links.clear()
        self._missing.clear()
        self.cached_bytes = 0


class AddressBook:
    """Remember signed addresses, so a picture keeps its own.

    A browser keeps pictures by address. A new signature for every answer would
    make it load every poster again each time a card is refreshed.
    """

    def __init__(
        self,
        sign: Callable[[str], str],
        clock: Callable[[], float],
        *,
        reuse: float,
        max_entries: int = 2 * MAX_LINKS,
    ) -> None:
        """Hand out an address again for ``reuse`` seconds."""
        self._sign = sign
        self._clock = clock
        self._reuse = reuse
        self._max_entries = max_entries
        self._known: OrderedDict[str, tuple[str, float]] = OrderedDict()

    def address(self, path: str) -> str:
        """Signed form of a path."""
        now = self._clock()
        known = self._known.get(path)
        if known is not None and now < known[1]:
            self._known.move_to_end(path)
            return known[0]
        signed = self._sign(path)
        self._known[path] = (signed, now + self._reuse)
        self._known.move_to_end(path)
        while len(self._known) > self._max_entries:
            self._known.popitem(last=False)
        return signed


__all__ = [
    "ANY_TOKEN",
    "CACHE_BYTES",
    "AddressBook",
    "Picture",
    "PictureRef",
    "PictureStore",
    "SiloError",
]
