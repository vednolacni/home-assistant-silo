"""The options of ha-silo, in the dialog that Home Assistant builds from them."""

from __future__ import annotations

from pathlib import Path

from playwright.async_api import Locator, Page, expect
import pytest

from tests.live.conftest import MARTA, NOW
from tests.live.home import Home

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def open_options(page: Page) -> Locator:
    """Go to the page of the integration and open its options."""
    await page.goto("/config/integrations/integration/ha_silo")
    await page.get_by_role("button", name="Configure", exact=True).first.click()
    dialog = page.locator("dialog-data-entry-flow")
    await expect(dialog.get_by_text("What would you like to set up?")).to_be_visible()
    return dialog


async def test_the_tvs_to_play_on(page: Page) -> None:
    """The form offers the devices that Silo knows."""
    dialog = await open_options(page)
    await dialog.get_by_text("Play on a TV (experimental)").click()
    await expect(dialog.get_by_text("Playback device").first).to_be_visible()
    await expect(dialog.get_by_text("Living room TV").first).to_be_visible()


async def test_save_the_options(page: Page, home: Home, artifacts: Path) -> None:
    """Afterwards ha-silo starts anew, and the cards carry on."""
    dialog = await open_options(page)
    await dialog.get_by_text("General", exact=True).click()
    for label in ("Update interval", "Entities for profiles", "Profiles for the dashboard"):
        await expect(dialog.get_by_text(label).first).to_be_visible()
    await page.screenshot(path=artifacts / "options.png")
    await dialog.locator('ha-button[slot="primaryAction"]').click()
    await expect(dialog.locator("step-flow-create-entry")).to_be_visible()
    await dialog.locator('ha-button[slot="primaryAction"]').click()
    await expect(dialog.locator("step-flow-create-entry")).to_have_count(0)

    await home.wait_for_state(MARTA, "idle")
    await page.goto("/silo-check/plain")
    await expect(page.locator(f"{NOW} .quiet-text")).to_have_text("Nothing is playing")
