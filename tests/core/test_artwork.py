"""Pictures: kept within bounds, read once, and renewed when a link expires."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from custom_components.silomatic.api import (
    SiloApiError,
    SiloClient,
    SiloConnectionError,
    SiloNotFoundError,
    SiloUnavailableError,
)
from custom_components.silomatic.artwork import (
    MISSING_LIFE,
    PARALLEL_READS,
    AddressBook,
    PictureRef,
    PictureStore,
)
from custom_components.silomatic.shelf import Art
from tests.fake_silo import FakeSilo


class Bench:
    """A store whose links, titles and time a test controls."""

    def __init__(self, **options: Any) -> None:
        self.now = 1000.0
        self.pictures: dict[str, tuple[bytes, str]] = {}
        self.titles: dict[str, dict[str, Any]] = {}
        self.errors: dict[str, Exception] = {}
        self.links: list[str] = []
        self.reads: list[str] = []
        self.gate: asyncio.Event | None = None
        self.asked = asyncio.Event()
        self.busy = self.busiest = 0
        self.store = PictureStore(self.fetch_link, self.read_title, lambda: self.now, **options)

    async def fetch_link(self, link: str) -> tuple[bytes, str] | None:
        self.links.append(link)
        self.asked.set()
        self.busy += 1
        self.busiest = max(self.busiest, self.busy)
        try:
            await asyncio.sleep(0)
            if self.gate is not None:
                await self.gate.wait()
            if link in self.errors:
                raise self.errors[link]
            if link not in self.pictures:
                raise SiloNotFoundError(404)
            return self.pictures[link]
        finally:
            self.busy -= 1

    async def read_title(self, ref: PictureRef) -> dict[str, Any]:
        self.reads.append(ref.content_id)
        await asyncio.sleep(0)
        if ref.content_id not in self.titles:
            raise SiloNotFoundError(404)
        return self.titles[ref.content_id]

    def add(self, name: str, data: bytes = b"data", *, still: bool | None = False) -> PictureRef:
        """A poster with a link that works."""
        link = f"/{name}?sig=1"
        self.pictures[link] = (data, "image/jpeg")
        art = Art("poster", link, None, still)
        ref = PictureRef("profile-1", name, "poster", 500, art.token)
        self.store.remember(ref, art)
        return ref


async def test_a_picture_is_read_once() -> None:
    """Whoever asks at the same time or later gets the same."""
    bench = Bench()
    ref = bench.add("a")
    pictures = await asyncio.gather(*(bench.store.fetch(ref) for _ in range(5)))
    pictures.append(await bench.store.fetch(ref))
    assert {(picture.data, picture.content_type) for picture in pictures} == {
        (b"data", "image/jpeg")
    }
    assert len(bench.links) == 1


async def test_the_cache_keeps_within_its_bytes() -> None:
    """The one that was not used for longest goes, and a huge one never stays."""
    bench = Bench(max_bytes=400)
    refs = [bench.add(f"p{number}", b"x" * 100) for number in range(5)]
    for ref in refs[:4]:
        await bench.store.fetch(ref)
    await bench.store.fetch(refs[0])
    await bench.store.fetch(refs[4])
    assert bench.store.cached_bytes == 400
    bench.links.clear()
    await bench.store.fetch(refs[0])
    assert bench.links == []
    await bench.store.fetch(refs[1])
    assert bench.links == ["/p1?sig=1"]

    huge = bench.add("huge", b"x" * 101)
    await bench.store.fetch(huge)
    await bench.store.fetch(huge)
    assert bench.links.count("/huge?sig=1") == 2
    assert bench.store.cached_bytes == 400


async def test_few_pictures_are_read_at_once() -> None:
    """A wall of posters does not become a wall of connections."""
    bench = Bench()
    refs = [bench.add(f"p{number}") for number in range(40)]
    await asyncio.gather(*(bench.store.fetch(ref) for ref in refs))
    assert bench.busiest == PARALLEL_READS


@pytest.mark.parametrize("status", [404, 403])
async def test_an_expired_link_is_renewed(status: int) -> None:
    """By reading the title again. Silo says 404, a storage service 403."""
    bench = Bench()
    ref = bench.add("a")
    del bench.pictures["/a?sig=1"]
    bench.errors["/a?sig=1"] = SiloApiError(status)
    bench.titles["a"] = {"type": "movie", "poster_url": "/a?sig=2"}
    bench.pictures["/a?sig=2"] = (b"again", "image/webp")
    assert (await bench.store.fetch(ref)).data == b"again"
    assert bench.links == ["/a?sig=1", "/a?sig=2"]
    assert bench.reads == ["a"]


async def test_a_link_nobody_remembers_is_looked_up() -> None:
    """After many other titles, or for a caller that has only ids."""
    bench = Bench()
    ref = PictureRef("profile-1", "a", "poster", 500, "0" * 12)
    bench.titles["a"] = {"type": "movie", "poster_url": "/a"}
    bench.pictures["/a"] = (b"x", "image/png")
    assert (await bench.store.fetch(ref)).data == b"x"


async def test_a_still_does_not_take_the_place_of_artwork() -> None:
    """The browser was told that there is nothing to hide."""
    bench = Bench()
    bench.titles["a"] = {
        "type": "episode",
        "backdrop_url": "/still",
        "backdrop_is_episode_still": True,
    }
    bench.pictures["/still"] = (b"x", "image/png")
    for still, found in ((False, False), (True, True)):
        art = Art("backdrop", f"/gone-{still}", None, still)
        ref = PictureRef("profile-1", "a", "backdrop", 1280, art.token)
        bench.store.remember(ref, art)
        if found:
            assert (await bench.store.fetch(ref)).data == b"x"
        else:
            with pytest.raises(SiloNotFoundError):
                await bench.store.fetch(ref)


async def test_a_missing_picture_is_not_asked_for_at_once_again() -> None:
    """A card that tries again costs nothing, until the wait is over."""
    bench = Bench()
    ref = bench.add("a")
    bench.pictures.clear()
    for _ in range(3):
        with pytest.raises(SiloNotFoundError):
            await bench.store.fetch(ref)
    assert (len(bench.links), len(bench.reads)) == (1, 1)
    bench.now += MISSING_LIFE + 1
    bench.pictures["/a?sig=1"] = (b"x", "image/jpeg")
    assert (await bench.store.fetch(ref)).data == b"x"


@pytest.mark.parametrize("error", [SiloUnavailableError(503), SiloConnectionError("x")])
async def test_a_failing_server_is_not_a_missing_picture(error: Exception) -> None:
    """The title is not read again for it, and the next request tries anew."""
    bench = Bench()
    ref = bench.add("a")
    bench.errors["/a?sig=1"] = error
    with pytest.raises(type(error)):
        await bench.store.fetch(ref)
    assert bench.reads == []
    bench.errors.clear()
    assert (await bench.store.fetch(ref)).data == b"data"


@pytest.mark.parametrize("kind", ["image/svg+xml", "text/html", "application/octet-stream", ""])
async def test_only_pictures_are_passed_on(kind: str) -> None:
    """Anything else would run in the browser under Home Assistant's address."""
    bench = Bench()
    ref = bench.add("a")
    bench.pictures["/a?sig=1"] = (b"<svg onload=alert(1)>", kind)
    with pytest.raises(SiloNotFoundError):
        await bench.store.fetch(ref)


@pytest.mark.parametrize(
    "change",
    [
        {"content_id": "../x"},
        {"content_id": "a" * 300},
        {"profile_id": ""},
        {"kind": "logo"},
        {"size": 501},
        {"token": "x"},
        {"token": "../../../../"},
    ],
)
async def test_a_reference_with_odd_parts_reaches_nobody(change: dict[str, Any]) -> None:
    """It is refused before anything is read."""
    parts = {
        "profile_id": "p",
        "content_id": "a",
        "kind": "poster",
        "size": 500,
        "token": "0" * 12,
    }
    bench = Bench()
    assert PictureRef(**parts).is_valid
    with pytest.raises(SiloNotFoundError):
        await bench.store.fetch(PictureRef(**parts | change))
    assert (bench.links, bench.reads) == ([], [])


async def test_who_leaves_does_not_stop_the_others() -> None:
    """A closed page gives up its request; another page waits for the same."""
    bench = Bench()
    bench.gate = asyncio.Event()
    ref = bench.add("a")
    first = asyncio.create_task(bench.store.fetch(ref))
    second = asyncio.create_task(bench.store.fetch(ref))
    await bench.asked.wait()
    first.cancel()
    await asyncio.sleep(0)
    bench.gate.set()
    assert (await second).data == b"data"
    assert len(bench.links) == 1


async def test_closing_stops_what_is_under_way() -> None:
    """And nothing starts again."""
    bench = Bench()
    ref = bench.add("a")
    await bench.store.fetch(ref)
    bench.gate = asyncio.Event()
    bench.asked.clear()
    waiting = asyncio.create_task(bench.store.fetch(bench.add("b")))
    await bench.asked.wait()
    await bench.store.close()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert bench.store.cached_bytes == 0
    with pytest.raises(SiloNotFoundError):
        await bench.store.fetch(ref)


async def test_against_the_client(silo: FakeSilo, make_client: Callable[..., SiloClient]) -> None:
    """The key stays at home, and an unnamed type counts as JPEG."""
    client = make_client("sa_fake_key")
    link = silo.add_artwork("a/poster", b"x", content_type=None)
    art = Art("poster", link)
    ref = PictureRef("profile-1", "a", "poster", 500, art.token)

    async def no_title(_: PictureRef) -> dict[str, Any]:
        raise AssertionError("the link works")

    store = PictureStore(client.fetch_image, no_title, lambda: 0.0)
    store.remember(ref, art)
    assert (await store.fetch(ref)).content_type == "image/jpeg"
    assert silo.requests[-1].bearer is None


def test_an_address_stays_the_same_for_a_while() -> None:
    """Then a new signature is due, and the book does not grow forever."""
    now, signed = [0.0], []

    def sign(path: str) -> str:
        signed.append(path)
        return f"{path}?authSig={len(signed)}"

    book = AddressBook(sign, lambda: now[0], reuse=100, max_entries=2)
    assert book.address("/a") == book.address("/a") == "/a?authSig=1"
    now[0] = 99
    assert book.address("/a") == "/a?authSig=1"
    now[0] = 100
    assert book.address("/a") == "/a?authSig=2"
    book.address("/b")
    book.address("/a")
    book.address("/c")
    assert book.address("/a") == "/a?authSig=2"
    assert book.address("/b") == "/b?authSig=5"
