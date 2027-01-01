"""The cards in the editor of a dashboard, which is all Home Assistant's own."""

from __future__ import annotations

from pathlib import Path

from playwright.async_api import Page, expect
import pytest

from tests.live.conftest import BOARD, LIBRARY, MARTA, NOW, SHELF, TV, WHO
from tests.live.home import Home

pytestmark = pytest.mark.asyncio(loop_scope="session")

NEW = "hui-dialog-create-card"
EDIT = "hui-dialog-edit-card"


async def test_add_a_card(page: Page, home: Home, artifacts: Path) -> None:
    """Find it among all the others, fill in its form, and save."""
    await page.goto("/silo-check/workshop?edit=1")
    await page.locator("hui-grid-section button.add").first.click()
    await page.locator(f'{NEW} ha-tab-group-tab[panel="card"]').click()
    await page.locator(f"{NEW} hui-card-picker ha-input-search input").fill("ha-silo")
    offers = page.locator(f"{NEW} hui-card-picker .card", has_text="ha-silo: ")
    await expect(offers).to_have_count(3)
    for card in (NOW, WHO, SHELF):
        await expect(offers.locator(card)).to_be_visible()
    await page.screenshot(path=artifacts / "card-picker.png")

    await offers.filter(has_text="now playing").locator(".overlay").click()
    for label in ("Player", "Title", "Layout"):
        await expect(page.locator(EDIT).get_by_text(label, exact=True).first).to_be_visible()
    await page.locator(f"{EDIT} ha-selector-text input").first.fill("Living room")
    await expect(page.locator(f"{EDIT} {NOW} .header")).to_have_text("Living room")
    await page.screenshot(path=artifacts / "card-editor.png")
    await page.locator(f'{EDIT} ha-button[slot="primaryAction"]').click()
    await expect(page.locator(f"{EDIT} ha-form")).to_have_count(0)

    config = await home.command("lovelace/config", url_path=BOARD)
    (view,) = (view for view in config["views"] if view["path"] == "workshop")
    saved = view["sections"][0]["cards"][-1]
    assert saved["type"] == f"custom:{NOW}"
    assert (saved["entity"], saved["title"]) == (TV, "Living room")


async def test_change_a_library_card(page: Page, artifacts: Path) -> None:
    """Its form asks ha-silo for the profiles and libraries to choose from."""
    await page.goto("/silo-check/workshop?edit=1")
    card = page.locator("hui-card-edit-mode", has=page.locator(SHELF)).first
    await card.hover()
    await card.locator(".control").click()
    await expect(page.locator(EDIT).get_by_text("Profile", exact=True).first).to_be_visible()
    form = await page.locator(f"{EDIT} ha-form").first.element_handle()
    await page.wait_for_function(
        """(form) => ["Marta (default)", "Ines", "Movies", "Shows"].every(
            (label) => JSON.stringify(form.schema).includes(label))""",
        arg=form,
    )
    await page.screenshot(path=artifacts / "library-editor.png")


@pytest.mark.parametrize("entity_id", [MARTA, LIBRARY])
async def test_the_cards_are_suggested(page: Page, entity_id: str) -> None:
    """Whoever begins with an entity of ha-silo gets its cards."""
    await page.goto("/silo-check/workshop?edit=1")
    await page.locator("hui-grid-section button.add").first.click()
    await page.locator(f"{NEW} hui-suggestion-entity-tree ha-input-search input").fill(entity_id)
    await page.locator(f'{NEW} [data-entity-id="{entity_id}"]').first.click()
    await expect(page.locator(f"{NEW} hui-suggestion-card {SHELF}")).to_be_visible()
    if entity_id == MARTA:
        await expect(page.locator(f"{NEW} hui-suggestion-card {NOW}")).to_be_visible()
