"""Pictures for the library card, as a browser asks for them."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from homeassistant.components.http.auth import DATA_SIGN_SECRET, async_sign_path
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import jwt
import pytest

from custom_components.silomatic.library_api import ADDRESS_REUSE
from tests.fake_silo import FakeSilo
from tests.ha.conftest import Clock, MockConfigEntry, choice, make_entry, setup_entry
from tests.ha.test_library_api import ask_well, library_requests, owner_profile, player

MOVIE = "movie-heat"


@pytest.fixture(autouse=True)
async def web_server(hass: HomeAssistant, silo: FakeSilo) -> None:
    """A web server, and one title with a poster."""
    silo.add_item("Heat", content_id=MOVIE, poster_url=silo.add_artwork("heat/poster", b"one"))
    assert await async_setup_component(hass, "http", {})


async def poster(client: Any, entity_id: str) -> str:
    """Address of the title's poster, as a list gives it."""
    answer = await ask_well(client, "items", entity_id, source="library")
    return answer["items"][0]["images"]["poster"]


async def loaded(
    hass: HomeAssistant, silo: FakeSilo, key: str, **options: Any
) -> tuple[MockConfigEntry, str]:
    """An entry and the player of its first profile."""
    entry = await setup_entry(hass, make_entry(silo, key, options=options))
    return entry, player(hass, entry, silo)


async def test_a_signed_address_needs_no_login(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    hass_ws_client: Any,
    hass_client_no_auth: Any,
) -> None:
    """An <img> cannot send one. Without the signature nothing is served."""
    _, entity_id = await loaded(hass, silo, live_key)
    address = await poster(await hass_ws_client(hass), entity_id)
    assert address.startswith("/api/silomatic/image/")
    browser = await hass_client_no_auth()

    response = await browser.get(address)
    assert response.status == 200
    assert await response.read() == b"one"
    assert response.headers["Content-Type"] == "image/jpeg"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "private, max-age=57600"
    # The key is not sent along with a link that is signed already.
    assert silo.requests_to("/artwork/*")[-1].bearer is None


async def test_a_bad_signature_is_no_failed_login(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    hass_ws_client: Any,
    hass_client_no_auth: Any,
) -> None:
    """Not found, never 401: Home Assistant bans browsers for those.

    An open page holds such addresses after every restart.
    """
    _, entity_id = await loaded(hass, silo, live_key)
    address = await poster(await hass_ws_client(hass), entity_id)
    browser = await hass_client_no_auth()
    path = urlsplit(address).path
    version = parse_qs(urlsplit(address).query)["v"][0]
    unsigned = f"{path}?v={version}"
    expired = async_sign_path(hass, unsigned, timedelta(seconds=-60), use_content_user=True)
    silo.clear_requests()
    with patch("homeassistant.components.http.ban.process_wrong_login") as wrong_login:
        for bad in (
            unsigned,
            f"{unsigned}&authSig=made.up.words",
            expired,
            # The signature is for this picture and no other.
            address.replace(MOVIE, "movie-other"),
            address.replace(version, "0" * 12),
        ):
            assert (await browser.get(bad)).status == 404, bad
        assert (await browser.get(address)).status == 200
        # A restart makes a new secret.
        hass.data[DATA_SIGN_SECRET] = "another secret of thirty-two bytes or more"
        assert (await browser.get(address)).status == 404
    wrong_login.assert_not_called()
    assert len(silo.requests_to("/artwork/*")) == 1


async def test_an_address_outlives_what_a_browser_keeps(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    hass_ws_client: Any,
    hass_client_no_auth: Any,
) -> None:
    """Within a day it is worth nothing, wherever it went."""
    _, entity_id = await loaded(hass, silo, live_key)
    address = await poster(await hass_ws_client(hass), entity_id)
    signature = parse_qs(urlsplit(address).query)["authSig"][0]
    claims = jwt.decode(signature, options={"verify_signature": False})
    assert claims["exp"] - claims["iat"] == timedelta(hours=24).total_seconds()

    browser = await hass_client_no_auth()
    kept = (await browser.get(address)).headers["Cache-Control"].removeprefix("private, max-age=")
    # An address that is handed out for the last time is still good for that long.
    assert ADDRESS_REUSE + timedelta(seconds=int(kept)) <= timedelta(hours=24)


async def test_the_same_picture_keeps_its_address(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """Though Silo signs its link anew, and through a reload. A new picture gets a new one."""
    entry, entity_id = await loaded(hass, silo, live_key)
    client = await hass_ws_client(hass)
    address = await poster(client, entity_id)
    silo.items[MOVIE]["poster_url"] = silo.add_artwork("heat/poster", b"one")
    assert await poster(client, entity_id) == address
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert await poster(client, entity_id) == address
    silo.items[MOVIE]["poster_url"] = silo.add_artwork("heat/other-poster", b"two")
    assert await poster(client, entity_id) != address


async def test_an_expired_link_is_renewed(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    hass_ws_client: Any,
    hass_client_no_auth: Any,
) -> None:
    """The browser does not notice."""
    _, entity_id = await loaded(hass, silo, live_key)
    address = await poster(await hass_ws_client(hass), entity_id)
    # A new signature makes the link that was remembered useless.
    silo.items[MOVIE]["poster_url"] = silo.add_artwork("heat/poster", b"again")
    silo.clear_requests()
    browser = await hass_client_no_auth()
    response = await browser.get(address)
    assert (response.status, await response.read()) == (200, b"again")
    assert [request.status for request in silo.requests_to("/artwork/*")] == [404, 200]
    lookup = silo.requests_to(f"/catalog/items/{MOVIE}")
    assert [request.profile_id for request in lookup] == [owner_profile(silo)["id"]]
    # The second time it comes from memory.
    assert (await browser.get(address)).status == 200
    assert len(silo.requests_to("/artwork/*")) == 2
    pictures = entry_pictures(hass, entity_id)
    assert pictures.cached_bytes == len(b"again")


def entry_pictures(hass: HomeAssistant, entity_id: str) -> Any:
    """The picture store of the entry a player belongs to."""
    entity = er.async_get(hass).async_get(entity_id)
    assert entity is not None
    assert entity.config_entry_id is not None
    entry = hass.config_entries.async_get_entry(entity.config_entry_id)
    assert entry is not None
    return entry.runtime_data.pictures


async def test_a_signed_address_dies_with_the_release_of_its_profile(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    clock: Clock,
    hass_ws_client: Any,
    hass_client_no_auth: Any,
) -> None:
    """A good signature is not enough: the profile has to be on dashboards still."""
    entry, entity_id = await loaded(hass, silo, live_key)
    address = await poster(await hass_ws_client(hass), entity_id)
    browser = await hass_client_no_auth()
    assert (await browser.get(address)).status == 200

    owner_profile(silo)["has_pin"] = True
    clock.move(601)
    assert (await browser.get(address)).status == 404

    owner_profile(silo)["has_pin"] = False
    clock.move(601)
    assert (await browser.get(address)).status == 200
    hass.config_entries.async_update_entry(entry, options=choice(silo.owner))
    assert (await browser.get(address)).status == 404
    hass.config_entries.async_update_entry(entry, options={})
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert (await browser.get(address)).status == 404


async def test_a_login_in_place_of_a_signature(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    hass_client: Any,
    hass_admin_user: Any,
) -> None:
    """Then the rights of the user who asks count, and odd parts lead nowhere."""
    entry, _ = await loaded(hass, silo, live_key)
    profile_id = owner_profile(silo)["id"]
    base = f"/api/silomatic/image/{entry.entry_id}/{profile_id}"
    # Any name of a picture will do: the title is looked up.
    good = f"{base}/{MOVIE}/poster/500?v={'0' * 12}"
    client = await hass_client()
    assert (await client.get(good)).status == 200
    silo.clear_requests()
    for bad in (
        good.replace("/500", "/501"),
        good.replace("/500", "/x"),
        good.replace("/poster/", "/logo/"),
        good.replace(MOVIE, "a%2Fb"),
        good.replace(MOVIE, "x" * 201),
        good.replace("v=", "w="),
        good.replace(profile_id, "somebody"),
        good.replace(entry.entry_id, "another-entry"),
    ):
        assert (await client.get(bad)).status == 404, bad
    assert library_requests(silo) == []

    hass_admin_user.groups = []
    assert (await client.get(good)).status == 404


async def test_a_picture_that_is_none(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    hass_ws_client: Any,
    hass_client_no_auth: Any,
) -> None:
    """A document that could hold a script stops here, and so does a failure."""
    link = silo.add_artwork("heat/poster", b"<svg onload='alert(1)'/>", "image/svg+xml")
    silo.items[MOVIE]["poster_url"] = link
    _, entity_id = await loaded(hass, silo, live_key)
    client = await hass_ws_client(hass)
    browser = await hass_client_no_auth()
    assert (await browser.get(await poster(client, entity_id))).status == 404

    silo.items[MOVIE]["poster_url"] = silo.add_artwork("heat/new-poster")
    silo.fail("/artwork/*", 503, detail=f"see {silo.url}", times=1)
    address = await poster(client, entity_id)
    response = await browser.get(address)
    assert (response.status, await response.read()) == (502, b"")
    assert (await browser.get(address)).status == 200
