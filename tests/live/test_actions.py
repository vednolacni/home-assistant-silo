"""What somebody can do with the cards, and what of it arrives at Silo."""

from __future__ import annotations

from playwright.async_api import Page, expect
import pytest

from tests.fake_silo import FakeSilo, lifecycle
from tests.live.conftest import MARTA, NOW, SHELF, start_film
from tests.live.home import Home

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_a_message_reaches_the_screen(page: Page, silo: FakeSilo) -> None:
    """Silo's receipt comes back to the card."""
    session = await start_film(silo)
    await page.goto("/silo-check/plain")
    await page.locator(f"{NOW} .message-input").fill("Dinner is ready")
    await page.locator(f"{NOW} .send").click()
    answer = page.locator(f"{NOW} .answer")
    await expect(answer).to_have_attribute("data-tone", "success")
    await expect(answer).to_have_text("Shown on the screen")
    (command,) = silo.commands
    assert command["action"] == "message"
    assert command["message"] == "Dinner is ready"
    assert command["session_id"] == session["session_id"]


async def test_pause_resume_and_stop(page: Page, silo: FakeSilo) -> None:
    """Stopping takes a second press, because somebody is watching."""
    session = await start_film(silo)
    await page.goto("/silo-check/plain")
    toggle, stop = page.locator(f"{NOW} .toggle"), page.locator(f"{NOW} .stop")
    await toggle.click()
    await expect(page.locator(f"{NOW} .state-text")).to_have_text("Paused")
    await toggle.click()
    await expect(page.locator(f"{NOW} .state-text")).to_have_text("Playing")
    await stop.click()
    await expect(stop).to_have_text("Tap again to stop")
    await page.wait_for_timeout(500)
    await stop.click()
    await silo.wait_until(lambda: len(silo.commands) == 3, within=20, what="the stop command")
    assert [command["action"] for command in silo.commands] == ["pause", "resume", "stop"]
    await lifecycle(silo, "stopped", session)
    await expect(page.locator(f"{NOW} .quiet-text")).to_have_text("Nothing is playing")


async def test_why_a_title_did_not_start(page: Page, home: Home) -> None:
    """The library card reads the reason in the language of the page.

    Starting a title takes a TV that is paired, and there is none. What matters
    here is how Home Assistant hands an error and its text to a card.
    """
    await page.goto("/silo-check/plain")
    await expect(page.locator(f"{SHELF} .tile").first).to_be_visible()
    title = {"content_id": "movie-sample-1", "media_type": "movie"}
    reason = await page.locator(SHELF).evaluate(
        "(card, [player, title]) => card._playOn(player, title)", [MARTA, title]
    )
    assert reason and MARTA in reason
    # Home Assistant also writes down what it refuses.
    assert home.complaints()
    text = await page.evaluate(
        """async () => {
            const { hass } = document.querySelector("home-assistant");
            const localize = await hass.loadBackendTranslation("exceptions", "ha_silo");
            return localize("component.ha_silo.exceptions.no_live_control.message");
        }"""
    )
    assert text.startswith("The player has no live connection")
