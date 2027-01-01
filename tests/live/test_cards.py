"""The cards on a dashboard: what they draw, and whether they keep up."""

from __future__ import annotations

import re

from playwright.async_api import Page, expect
import pytest

from tests.fake_silo import FakeSilo, lifecycle
from tests.live.conftest import NOW, POSTER_WIDTH, SHELF, WHO, start_film
from tests.live.home import Home

pytestmark = pytest.mark.asyncio(loop_scope="session")

ON = re.compile(r"\bon\b")


async def test_nothing_is_playing(page: Page) -> None:
    """All three cards are there, and none of them is an error."""
    await page.goto("/silo-check/plain")
    await expect(page.locator(f"{NOW} .quiet-text")).to_have_text("Nothing is playing")
    await expect(page.locator(f"{WHO} .quiet-text")).to_have_text("Nobody is watching")
    await expect(page.locator(f"{SHELF} .tile", has_text="Granite Tide")).to_be_visible()
    await expect(page.locator("hui-error-card")).to_have_count(0)


async def test_playback_shows_up_by_itself(page: Page, silo: FakeSilo) -> None:
    """A film that starts, is paused and ends. Nobody touches the page."""
    await page.goto("/silo-check/plain")
    await expect(page.locator(f"{NOW} .quiet-text")).to_be_visible()

    session = await start_film(silo)
    for card in (NOW, WHO):
        await expect(page.locator(f"{card} .title")).to_have_text("Granite Tide")
        await expect(page.locator(f"{card} .person")).to_have_text("Marta")
        poster = page.locator(f"{card} .poster img")
        await expect(poster).to_be_visible()
        await expect(poster).to_have_js_property("naturalWidth", POSTER_WIDTH)
    await expect(page.locator(f"{WHO} .row")).to_have_count(1)
    await expect(page.locator(f"{WHO} .place")).to_have_text("Living room TV")
    await expect(page.locator(f"{SHELF} .mark-watching", has_text="Marta")).to_be_visible()

    await lifecycle(silo, "paused", session)
    await expect(page.locator(f"{NOW} .state-text")).to_have_text("Paused")
    await lifecycle(silo, "stopped", session)
    await expect(page.locator(f"{NOW} .quiet-text")).to_be_visible()
    await expect(page.locator(f"{WHO} .row")).to_have_count(0)


async def test_the_position_moves(page: Page, silo: FakeSilo) -> None:
    """It counts on while the film plays, stands still in a pause, and jumps."""
    session = await start_film(silo)
    await page.goto("/silo-check/plain")
    elapsed = page.locator(f"{NOW} .elapsed")
    await expect(elapsed).to_have_text(re.compile("^10:"))
    await expect(elapsed).not_to_have_text(await elapsed.inner_text())

    session["position_seconds"] = 1200.0
    await lifecycle(silo, "paused", session)
    await expect(elapsed).to_have_text("20:00")
    await page.wait_for_timeout(2500)
    await expect(elapsed).to_have_text("20:00")

    session["position_seconds"] = 3000.0
    await lifecycle(silo, "resumed", session)
    await expect(elapsed).to_have_text(re.compile("^50:"))


async def test_the_power_button_follows_another_entity(page: Page, home: Home) -> None:
    """The card looks at more than its player."""
    await page.goto("/silo-check/plain")
    power = page.locator(f"{NOW} .power")
    await expect(power).to_be_visible()
    await expect(power).not_to_have_class(ON)
    await home.call("input_boolean.turn_on", entity_id="input_boolean.tv")
    await expect(power).to_have_class(ON)
    await power.click()
    await expect(power).not_to_have_class(ON)
    assert await home.state("input_boolean.tv") == "off"


@pytest.mark.parametrize("view", ["shy", "sections"])
async def test_a_card_with_nothing_to_show_hides(page: Page, silo: FakeSilo, view: str) -> None:
    """Home Assistant takes it off the page, and brings it back."""
    await page.goto(f"/silo-check/{view}")
    await expect(page.get_by_text("Always here")).to_be_visible()
    # In the sections they come after those that always have something to say.
    cards = [page.locator(card).last for card in (NOW, WHO)]
    if view == "sections":
        for card in (NOW, WHO, SHELF):
            await expect(page.locator(card).first).to_be_visible()
        cards = [page.locator("hui-grid-section").nth(1).locator(card) for card in (NOW, WHO)]
    for card in cards:
        await expect(card).not_to_be_visible()

    session = await start_film(silo)
    for card in cards:
        await expect(card).to_be_visible()
        await expect(card.locator(".title")).to_have_text("Granite Tide")
    await lifecycle(silo, "stopped", session)
    for card in cards:
        await expect(card).not_to_be_visible()


async def test_cards_inside_of_cards(page: Page, silo: FakeSilo, home: Home) -> None:
    """A card that was put away while a film began knows of it when it returns."""
    await page.goto("/silo-check/nested")
    stack = page.locator("hui-vertical-stack-card")
    for card in (NOW, WHO, SHELF):
        await expect(stack.locator(card)).to_be_visible()

    inside = page.locator("hui-conditional-card").locator(NOW)
    await expect(inside).not_to_be_visible()
    await home.call("input_boolean.turn_on", entity_id="input_boolean.evening")
    await expect(inside.locator(".quiet-text")).to_be_visible()
    await home.call("input_boolean.turn_off", entity_id="input_boolean.evening")
    await expect(inside).not_to_be_visible()
    await start_film(silo)
    await expect(stack.locator(f"{NOW} .title")).to_have_text("Granite Tide")
    await home.call("input_boolean.turn_on", entity_id="input_boolean.evening")
    await expect(inside.locator(".title")).to_have_text("Granite Tide")
    await home.call("input_boolean.turn_off", entity_id="input_boolean.evening")
