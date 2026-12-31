"""The diagnostics download, which people attach to public bug reports."""

from __future__ import annotations

import json
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.ha_silo.diagnostics import async_get_config_entry_diagnostics
from tests.fake_silo import FakeSilo
from tests.ha.conftest import SERVER_ID, choice, connect, make_entry, poll, setup_entry


async def test_the_download_names_nobody(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, live_key: str, hass_client: Any
) -> None:
    """No key, address, person, device or title, wherever the server mentions one."""
    profile = silo.profiles[silo.owner["id"]][0]
    silo.add_library("Hidden Shelf", library_id="lib-hidden-shelf")
    silo.add_item("Paper Harbor", content_id="m-paper-harbor", library="lib-hidden-shelf")
    silo.add_device("Bedroom Projector", device_id="dev-projector")
    silo.add_session(
        device_id="dev-projector",
        media_item_id="m-granite-tide",
        client_ip="192.0.2.77",
        client_name="Silo TV",
        adaptation_reasons=["moon_phase", "192.0.2.79 is too slow"],
    )
    silo.server_status.update(
        restart_required=True, restart_required_reason="The address 192.0.2.78 changed."
    )
    entry = await connect(
        hass,
        silo,
        make_entry(
            silo,
            admin_key,
            live_key,
            created_key_id="created-4711",
            options={
                "profile_id": profile["id"],
                **choice(silo.owner, profile["id"], with_pin=[profile["id"]]),
                **choice(
                    {"id": "account-of-ines"},
                    "profile-of-ines",
                    with_pin=["profile-of-ines"],
                    option="calendar_profiles",
                ),
            },
        ),
    )
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "diagnostics", {})
    await hass.async_block_till_done()
    client = await hass_client()

    response = await client.get(f"/api/diagnostics/config_entry/{entry.entry_id}")

    assert response.status == 200
    data = (await response.json())["data"]
    text = json.dumps(data).casefold()
    for secret in (
        admin_key,
        live_key,
        "created-4711",
        silo.url,
        "127.0.0.1",
        SERVER_ID,
        "marta",
        profile["id"],
        "profile-of-ines",
        "account-of-ines",
        "hidden shelf",
        "lib-hidden-shelf",
        "paper harbor",
        "m-paper-harbor",
        "bedroom projector",
        "dev-projector",
        "granite tide",
        "m-granite-tide",
        "192.0.2.",
        "/srv/media",
    ):
        assert secret.casefold() not in text, secret

    # What a report is for is there.
    assert data["entry"]["state"] == "loaded"
    assert data["hub"]["server_version"] == "1.0.0-fake"
    assert len(data["hub"]["keys"]) == 2
    assert data["realtime"]["connected"] is True
    assert data["realtime"]["sessions_live"] is True
    assert data["counts"] == {"profiles": 1, "devices": 1, "libraries": 1, "sessions": 1}
    assert data["library_types"] == {"movies": 1}
    assert data["library"]["totals"]["movie"] == 1
    assert data["server"]["resources"]["system"]["cpu_pct"] == 17
    assert data["server"]["status"]["restart_required"] is True
    (session,) = data["sessions"]
    assert session["client_name"] == "Silo TV"
    assert session["play_method"] == "direct"
    # Also a reason that ha-silo has no text for yet.
    assert session["adaptation_reasons"] == ["moon_phase"]


async def test_a_failing_coordinator_is_described(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The kind of the error helps, and its text could hold the address."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    silo.fail("/admin/sessions", 503)
    await poll(hass, entry)

    data = await async_get_config_entry_diagnostics(hass, entry)

    sessions = data["coordinators"]["sessions"]
    assert sessions["last_update_success"] is False
    assert sessions["failure"] == {
        "type": "SiloUnavailableError",
        "status": 503,
        "code": "dependency_unavailable",
    }
    assert data["coordinators"]["server"]["failure"] is None


async def test_an_entry_that_never_loaded(hass: HomeAssistant, silo: FakeSilo) -> None:
    """This is when diagnostics are needed most."""
    entry = await setup_entry(hass, make_entry(silo, "sa_fake_unknown"))

    data = await async_get_config_entry_diagnostics(hass, entry)

    assert set(data) == {"entry"}
    assert data["entry"]["state"] == "setup_error"
    assert "sa_fake_unknown" not in json.dumps(data)
