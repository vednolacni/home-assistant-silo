"""The stream details, in the dialog that Home Assistant opens for a player."""

from __future__ import annotations

from pathlib import Path

from playwright.async_api import Page, expect
import pytest

from tests.fake_silo import FakeSilo, lifecycle
from tests.live.conftest import MARTA, NOW, PHONE, start_film
from tests.live.home import Home

pytestmark = pytest.mark.asyncio(loop_scope="session")

CONTROLS = "ha-more-info-dialog more-info-content"
DETAILS = "ha-more-info-dialog ha-silo-stream-details"
#: What becomes of a stream that the TV cannot play as it is.
CONVERTED = {
    "play_method": "transcode",
    "effective_play_method": "transcode",
    "adaptation_reasons": ["resolution_limit", "audio_channels_unsupported"],
    "video_decision": "transcode",
    "audio_decision": "transcode",
    "transcode_audio": True,
    "source_video_codec": "hevc",
    "source_video_resolution": "2160p",
    "source_video_height": 1606,
    "source_audio_codec": "eac3",
    "source_audio_channels": 6,
    "target_video_codec": "h264",
    "target_resolution": "804p",
    "target_audio_codec": "aac",
    "target_audio_channels": 2,
}


async def open_dialog(page: Page, entity_id: str) -> None:
    """Open the dialog of an entity, as a card does it."""
    await page.evaluate(
        """(entityId) => document.querySelector("home-assistant").dispatchEvent(
            new CustomEvent("hass-more-info", { detail: { entityId } }))""",
        entity_id,
    )
    await expect(page.locator(CONTROLS)).to_be_visible()


async def test_the_details_follow_the_stream(page: Page, silo: FakeSilo, artifacts: Path) -> None:
    """The dialog is open while the stream becomes another one, and then ends."""
    session = await start_film(silo)
    await page.goto("/silo-check/plain")
    await page.locator(f"{NOW} .details").click()
    await expect(page.locator(CONTROLS)).to_be_visible()
    await expect(page.locator(DETAILS)).to_be_visible()
    await expect(page.locator(f"{DETAILS} .badge").first).to_have_text("Direct play")

    session.update(CONVERTED)
    await lifecycle(silo, "resumed", session)
    reasons = page.locator(f"{DETAILS} dd", has_text="The resolution is too high for the device")
    await expect(reasons).to_be_visible()
    await expect(reasons).to_contain_text("The audio has too many channels for the device")
    await expect(page.locator(f"{DETAILS} .badge").first).to_have_text("Transcoding")
    await expect(page.locator(DETAILS)).to_have_count(1)
    await page.screenshot(path=artifacts / "converted-stream.png")

    await lifecycle(silo, "stopped", session)
    await expect(page.locator(DETAILS)).to_have_count(0)
    await expect(page.locator(CONTROLS)).to_be_visible()


async def test_the_details_on_a_phone(page: Page, silo: FakeSilo) -> None:
    """Home Assistant's dialog is another one there, and has less room."""
    await page.set_viewport_size(PHONE)
    await start_film(silo, **CONVERTED)
    await page.goto("/silo-check/plain")
    await page.locator(f"{NOW} .details").click()
    details = page.locator(DETAILS)
    await expect(details).to_be_visible()
    reason = details.get_by_text("The audio has too many channels for the device")
    await reason.scroll_into_view_if_needed()
    await expect(reason).to_be_in_viewport(ratio=1)
    box = await details.bounding_box()
    assert box
    assert box["x"] >= 0
    assert box["x"] + box["width"] <= PHONE["width"]


async def test_one_dialog_after_the_other(page: Page, silo: FakeSilo) -> None:
    """The details come back with the player, and stay away from other entities."""
    await start_film(silo)
    await page.goto("/silo-check/plain")
    await expect(page.locator(f"{NOW} .title")).to_be_visible()
    for _ in range(2):
        await open_dialog(page, MARTA)
        await expect(page.locator(DETAILS)).to_have_count(1)
        await expect(page.locator(DETAILS)).to_be_visible()
        await page.keyboard.press("Escape")
        await expect(page.locator(CONTROLS)).not_to_be_visible()
    await open_dialog(page, "input_boolean.evening")
    await page.wait_for_timeout(1000)
    await expect(page.locator(DETAILS)).to_have_count(0)


async def test_a_page_that_opens_with_the_dialog(page: Page, silo: FakeSilo, home: Home) -> None:
    """There the dialog can be faster than the module of ha-silo."""
    if [int(part) for part in home.version.split(".")[:2]] < [2026, 12]:
        pytest.skip("this Home Assistant has no such address")
    await start_film(silo)
    await page.goto(f"/silo-check/plain?more-info-entity-id={MARTA}")
    await expect(page.locator(CONTROLS)).to_be_visible()
    await expect(page.locator(DETAILS)).to_be_visible()
    await expect(page.locator(DETAILS)).to_have_count(1)


async def test_silo_goes_away_and_comes_back(page: Page, silo: FakeSilo, home: Home) -> None:
    """Without a state there are no details. The same dialog has them again later."""
    await start_film(silo)
    await page.goto("/silo-check/plain")
    await expect(page.locator(f"{NOW} .title")).to_be_visible()
    await open_dialog(page, MARTA)
    await expect(page.locator(DETAILS)).to_be_visible()

    silo.fail("*", 503)
    await silo.emit("sessions", "sessions.replaced")
    await expect(page.locator(DETAILS)).to_have_count(0)
    await expect(page.locator(f"{NOW} .quiet-text")).to_have_text("Unavailable")
    silo.clear_faults()
    await silo.emit("sessions", "sessions.replaced")
    await expect(page.locator(DETAILS)).to_be_visible()
    await expect(page.locator(DETAILS)).to_have_count(1)
    await expect(page.locator(f"{NOW} .title")).to_have_text("Granite Tide")
    # An outage is worth a line in the log.
    assert home.complaints()
