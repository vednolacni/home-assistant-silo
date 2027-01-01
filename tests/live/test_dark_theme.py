"""The dark theme, where a colour that Home Assistant gave up would be missed.

In the light theme nobody would notice: without a colour a browser takes black
on white, which looks right there.
"""

from __future__ import annotations

from pathlib import Path

from playwright.async_api import Locator, Page, expect
import pytest

from tests.fake_silo import FakeSilo
from tests.live.conftest import NOW, SHELF, WHO, start_film
from tests.live.test_library import DIALOG, TILE
from tests.live.test_more_info import CONVERTED, DETAILS

pytestmark = pytest.mark.asyncio(loop_scope="session")

IS_DARK = "document.querySelector('home-assistant')?.hass?.themes?.darkMode"
#: How much brighter a text is than what stands behind it, from -255 to 255.
BRIGHTER = """
(element) => {
  const brightness = (colour) => {
    const [red, green, blue] = colour.match(/[\\d.]+/g).map(Number);
    return (red + green + blue) / 3;
  };
  let behind = element;
  let colour = "";
  // Out through the shadow roots, to the first colour that lets nothing through.
  while (!colour.startsWith("rgb(")) {
    behind = behind.assignedSlot ?? behind.parentNode ?? behind.host;
    colour = behind instanceof Element ? getComputedStyle(behind).backgroundColor : "";
  }
  return brightness(getComputedStyle(element).color) - brightness(colour);
}
"""


async def assert_light_on_dark(text: Locator) -> None:
    """Expect a text that can be read in the dark theme."""
    await expect(text).to_be_visible()
    brighter = await text.evaluate(BRIGHTER)
    assert brighter > 90, text


async def test_the_dark_theme(page: Page, silo: FakeSilo, artifacts: Path) -> None:
    """The cards, the stream details and the details of a film can be read."""
    await page.emulate_media(color_scheme="dark")
    await start_film(silo, **CONVERTED)
    await page.goto("/silo-check/plain")
    await page.wait_for_function(IS_DARK)
    for text in (
        *(f"{NOW} .title", f"{NOW} .badge", f"{NOW} .remaining"),
        *(f"{WHO} .header", f"{WHO} .count", f"{WHO} .remaining"),
        *(f"{SHELF} .header", f"{SHELF} .tile-title", f"{SHELF} .tile-subtitle"),
    ):
        await assert_light_on_dark(page.locator(text).first)
    await page.screenshot(path=artifacts / "dark-cards.png")

    await page.locator(f"{NOW} .details").click()
    for text in ("dt", "dd", ".badge"):
        await assert_light_on_dark(page.locator(f"{DETAILS} {text}").first)
    await page.screenshot(path=artifacts / "dark-stream-details.png")
    await page.keyboard.press("Escape")
    await expect(page.locator(DETAILS)).not_to_be_visible()

    await page.locator(TILE, has_text="Granite Tide").click()
    for text in ("h2", ".details-overview"):
        await assert_light_on_dark(page.locator(f"{DIALOG} {text}"))
