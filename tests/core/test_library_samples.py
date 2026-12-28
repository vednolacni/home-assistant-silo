"""The sample answers for the card's author are what the code answers."""

from __future__ import annotations

import os
import time
from typing import Any

import pytest

from custom_components.silomatic.browse import ItemsRequest, LibraryReader
from custom_components.silomatic.shelf import STILL_SIZE, Art, Shelf
from tests.core import library_samples as samples
from tests.core.library_samples import reader_for
from tests.fake_silo import FakeSilo

#: Members an answer may have, by the place they have in it.
TOP_LEVEL = {
    "items": {"items", "next_cursor", "total", "total_exact"},
    "item_movie": {"item"},
    "item_series": {"item", "seasons"},
    "episodes": {"items"},
}


async def ask(reader: LibraryReader, profile_id: str, request: dict[str, Any]) -> Any:
    """Answer a request as the websocket command does."""

    def picture(content_id: str, art: Art, size: int) -> str:
        path = (
            f"/api/silomatic/image/{samples.ENTRY_ID}/{profile_id}/{content_id}/{art.kind}/{size}"
        )
        return f"{path}?v={art.token}&authSig={samples.SIGNATURE}"

    shelf = Shelf(picture, samples.SERVER)
    if request["command"] == "items":
        wanted = ItemsRequest(source=request["source"], limit=request["limit"])
        return await reader.items(profile_id, wanted, shelf)
    if request["command"] == "item":
        return await reader.item(profile_id, request["content_id"], shelf)
    shelf = Shelf(picture, samples.SERVER, backdrop_size=STILL_SIZE)
    number = request["season_number"]
    return {"items": await reader.episodes(profile_id, request["series_id"], number, shelf)}


@pytest.mark.parametrize("name", list(samples.REQUESTS))
async def test_a_sample_is_what_the_code_answers(name: str, silo: FakeSilo) -> None:
    """Fails when the answer changes and the file does not."""
    samples.fill(silo)
    async with reader_for(silo, time.monotonic) as (reader, profile_id):
        answer = await ask(reader, profile_id, samples.REQUESTS[name])
    answer = samples.neutral(
        answer, server=silo.url, entry_id=samples.ENTRY_ID, profile_id=profile_id
    )
    if os.environ.get("SILOMATIC_WRITE_SAMPLES"):
        samples.write(name, answer)
    assert answer == samples.read(name)
    assert answer.keys() == TOP_LEVEL[name]


def test_the_page_shows_every_case_the_card_has_to_draw() -> None:
    """A page of titles that differ in what they have."""
    page = samples.read("items")
    movie, series, started, proposed, bare = page["items"]
    assert page["next_cursor"]
    assert (movie["media_type"], series["media_type"]) == ("movie", "series")
    assert series["unwatched_count"] == 5
    assert started["progress"] == {"position": 612.5, "duration": 1860.0}
    assert (started["next_up"], proposed["next_up"], proposed["spoiler"]) == (False, True, True)
    assert "images" not in bare


def test_samples_hold_nothing_of_the_server() -> None:
    """No link of Silo's, no file name, and no empty value."""

    def check(value: Any) -> None:
        assert value not in (None, "", [], {})
        for inner in value.values() if isinstance(value, dict) else ():
            check(inner)
        for inner in value if isinstance(value, list) else ():
            check(inner)

    for name in (*samples.REQUESTS, "overview", "error"):
        text = (samples.FOLDER / f"{name}.json").read_text("utf-8")
        for word in ("/api/v2", "sig=", ".mkv", "/srv/"):
            assert word not in text.replace("authSig=", ""), (name, word)
        check(samples.read(name))
