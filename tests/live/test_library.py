"""The library card: titles, pictures, details, and news from Silo."""

from __future__ import annotations

from playwright.async_api import Page, expect
import pytest

from tests.core.library_samples import MOVIE
from tests.fake_silo import FakeSilo
from tests.live.conftest import PHONE, POSTER_WIDTH, SHELF, add_pictures
from tests.live.home import Home

pytestmark = pytest.mark.asyncio(loop_scope="session")

TILE = f"{SHELF} .tile"
DIALOG = f"{SHELF} dialog.details-dialog"


async def test_titles_and_pictures(page: Page) -> None:
    """Posters come through Home Assistant, under addresses that it signed."""
    await page.goto("/silo-check/plain")
    for title in ("Granite Tide", "Paper Lighthouses"):
        poster = page.locator(TILE, has_text=title).locator(".art img")
        await expect(poster).to_have_js_property("naturalWidth", POSTER_WIDTH)
    await expect(page.locator(f"{SHELF} .header")).to_contain_text("New")


async def test_a_new_title_arrives(page: Page, silo: FakeSilo) -> None:
    """Silo tells of it, and the open page shows it."""
    await page.goto("/silo-check/plain")
    await expect(page.locator(TILE).first).to_be_visible()
    item = silo.add_item("Newcomer", library="1", added_at="2026-12-30T09:00:00.000Z")
    add_pictures(silo, item)
    news = {"content_id": item["content_id"], "change": "added"}
    await silo.emit("catalog", "catalog.item.changed", news)
    # ha-silo waits a moment for more, as titles often come in numbers.
    await expect(page.locator(TILE, has_text="Newcomer")).to_be_visible(timeout=60_000)


async def test_search(page: Page) -> None:
    """Only what was looked for stays."""
    await page.goto("/silo-check/plain")
    await expect(page.locator(TILE, has_text="Granite Tide")).to_be_visible()
    await page.locator(f"{SHELF} .search-input").fill("orchard")
    await expect(page.locator(TILE)).to_have_count(1)
    await expect(page.locator(TILE)).to_contain_text("Quiet Orchard")


async def test_the_details_of_a_film(page: Page, silo: FakeSilo, home: Home) -> None:
    """Read them, mark the film as watched, and start a script with it."""
    await page.goto("/silo-check/plain")
    await page.locator(TILE, has_text="Granite Tide").click()
    dialog = page.locator(DIALOG)
    await expect(dialog).to_be_visible()
    await expect(dialog.locator("h2")).to_have_text("Granite Tide")
    await expect(dialog.locator(".details-overview")).to_contain_text("harbour pilot")
    poster = dialog.locator(".poster img")
    await expect(poster).to_have_js_property("naturalWidth", POSTER_WIDTH)

    await dialog.get_by_role("button", name="Mark as watched").click()
    await expect(dialog.get_by_role("button", name="Watched. Mark as not watched")).to_be_visible()
    assert MOVIE in {content_id for _, _, content_id in silo.watched}

    await dialog.locator(".action", has_text="Choose").click()
    await home.wait_for_state("input_text.chosen", "Granite Tide")
    await dialog.locator(".details-close").click()
    await expect(dialog).not_to_be_visible()


async def test_a_film_on_a_phone(page: Page) -> None:
    """Its details fill the screen, and the way out stays in sight."""
    await page.set_viewport_size(PHONE)
    await page.goto("/silo-check/plain")
    await page.locator(TILE, has_text="Granite Tide").click()
    dialog, close = page.locator(DIALOG), page.locator(f"{DIALOG} .details-close")
    await expect(close).to_be_in_viewport(ratio=1)
    await dialog.get_by_text("Ada Quill").scroll_into_view_if_needed()
    await expect(close).to_be_in_viewport(ratio=1)
    await close.click()
    await expect(dialog).not_to_be_visible()


async def test_the_episodes_of_a_series(page: Page) -> None:
    """A season opens to its episodes, and an episode to its details."""
    await page.goto("/silo-check/plain")
    # The year tells the series from its episodes, which carry its title as well.
    await page.locator(TILE, has_text="Paper Lighthouses").filter(has_text="2022").click()
    dialog = page.locator(DIALOG)
    await dialog.locator(".season-head", has_text="Season 1").click()
    await dialog.locator(".episode", has_text="The Spare Bulb").click()
    await expect(dialog.locator("h2")).to_have_text("The Spare Bulb")
    await dialog.locator(".details-back").click()
    await expect(dialog.locator("h2")).to_have_text("Paper Lighthouses")
