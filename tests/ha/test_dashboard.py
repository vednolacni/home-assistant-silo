"""The dashboard cards are served by Home Assistant and announced to its frontend.

The frontend itself is not installed where these tests run. It is stood in for
by its name in the list of loaded components and by a patch of the one function
that tells it about a script; the web server is the real one.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.silomatic import dashboard
from tests.ha.conftest import DOMAIN

ANNOUNCE = "homeassistant.components.frontend.add_extra_js_url"
#: Every module the two cards are made of. A missing one is a card that never loads.
MODULES = (
    "silomatic-cards.js",
    "now-playing-card.js",
    "who-is-watching-card.js",
    "base-card.js",
    "shared.js",
    "i18n.js",
    "dom.js",
    "editor.js",
    "styles.js",
)


async def with_a_frontend(hass: HomeAssistant) -> None:
    """Start the web server and pretend that the frontend is loaded."""
    assert await async_setup_component(hass, "http", {})
    hass.config.components.add("frontend")


async def test_the_cards_are_served_and_announced(
    hass: HomeAssistant, hass_client_no_auth: Any
) -> None:
    """One address holds all modules; it is announced once and names its contents."""
    await with_a_frontend(hass)
    with patch(ANNOUNCE) as announce:
        url = await dashboard.async_register_cards(hass)
        again = await dashboard.async_register_cards(hass)

    assert url is not None
    assert again == url
    assert url.startswith(f"/{DOMAIN}_frontend/")
    assert url.endswith("/silomatic-cards.js")
    # Older frontends never refresh a file below a folder of these names.
    assert not {"static", "frontend_latest", "frontend_es5"} & set(url.split("/"))
    announce.assert_called_once_with(hass, url)

    # A browser loads the modules before anybody has logged in.
    client = await hass_client_no_auth()
    folder = url.rsplit("/", 1)[0]
    for name in MODULES:
        response = await client.get(f"{folder}/{name}")
        assert response.status == 200, name
        assert "javascript" in response.headers["Content-Type"], name
    entry = await (await client.get(url)).text()
    assert "customElements" in entry

    assert (await client.get(f"{folder}/missing.js")).status == 404


async def test_the_lasting_address_leads_to_the_current_one(
    hass: HomeAssistant, hass_client_no_auth: Any
) -> None:
    """A resource added by hand keeps working after an update."""
    await with_a_frontend(hass)
    with patch(ANNOUNCE):
        url = await dashboard.async_register_cards(hass)
    client = await hass_client_no_auth()

    response = await client.get(dashboard.RESOURCE_URL, allow_redirects=False)

    # Not a permanent redirect: a browser would keep the target of an old version.
    assert response.status == 302
    assert response.headers["Location"] == url


async def test_no_cards_without_a_frontend(hass: HomeAssistant) -> None:
    """A Home Assistant that shows nothing gets no cards and no error."""
    assert await dashboard.async_register_cards(hass) is None
    assert dashboard.DATA_ENTRY_URL not in hass.data

    assert await async_setup_component(hass, "http", {})
    assert await dashboard.async_register_cards(hass) is None
    assert dashboard.DATA_ENTRY_URL not in hass.data


async def test_setting_up_the_integration_registers_the_cards(hass: HomeAssistant) -> None:
    """The cards come with the integration, without a step for the user."""
    await with_a_frontend(hass)
    with patch(ANNOUNCE) as announce:
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()

    announce.assert_called_once()
    assert announce.call_args.args[1] == hass.data[dashboard.DATA_ENTRY_URL]


async def test_the_integration_sets_up_without_a_frontend(hass: HomeAssistant) -> None:
    """Nothing about the cards stands in the way of a setup without a frontend."""
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()

    assert dashboard.DATA_ENTRY_URL not in hass.data
