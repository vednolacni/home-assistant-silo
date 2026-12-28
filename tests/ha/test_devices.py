"""The device registry: the server, and the playback devices below it."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest

from tests.fake_silo import FakeSilo
from tests.ha.conftest import (
    DOMAIN,
    SERVER_ID,
    MockConfigEntry,
    connect,
    entity_ids,
    lifecycle,
    make_entry,
    poll,
    setup_entry,
    state_of,
    wait_for,
)

#: How Home Assistant's log introduces a use of something it has deprecated.
DEPRECATION = "Detected that"


def device(hass: HomeAssistant, entry: MockConfigEntry, identifier: str) -> dr.DeviceEntry | None:
    """Find one of the entry's devices."""
    for found in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id):
        if (DOMAIN, identifier) in found.identifiers:
            return found
    return None


def device_of(hass: HomeAssistant, entity_id: str) -> str | None:
    """Id of the device an entity belongs to."""
    registered = er.async_get(hass).async_get(entity_id)
    assert registered is not None
    return registered.device_id


async def test_playback_devices_hang_below_the_server(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Both supported releases link them, each in its own way, without a complaint."""
    silo.add_device("Living room TV", device_id="tv-1")
    entry = await connect(hass, silo, make_entry(silo, live_key))
    server = device(hass, entry, SERVER_ID)
    assert server is not None
    assert server.name == "Silo"
    assert server.sw_version == "1.0.0-fake"
    assert server.via_device_id is None

    await lifecycle(silo, "started", silo.add_session(device_id="tv-1", device_platform="tvos"))
    await wait_for(lambda: device(hass, entry, f"{SERVER_ID}_device_tv-1"), "the device")
    await hass.async_block_till_done()

    television = device(hass, entry, f"{SERVER_ID}_device_tv-1")
    assert television is not None
    assert television.via_device_id == server.id
    assert television.name == "Living room TV (Silo)"
    assert television.model == "tvos"
    # The player and the message target of a screen share its device.
    assert device_of(hass, "media_player.silomatic_living_room_tv") == television.id
    assert device_of(hass, "notify.silomatic_living_room_tv") == television.id
    assert device_of(hass, "media_player.silomatic_marta") == server.id
    assert device_of(hass, "sensor.silomatic_active_streams") == server.id
    assert DEPRECATION not in caplog.text


async def test_the_version_follows_the_server(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, caplog: pytest.LogCaptureFixture
) -> None:
    """An update restarts the server; the next check shows the new version."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    silo.clear_requests()
    silo.system_info["server_version"] = "1.1.0-fake"

    # The same start time: nothing says that the version could have changed.
    await poll(hass, entry, "server")
    assert not silo.requests_to("/system/info")

    silo.server_status["started_at"] = "2026-12-02T06:00:00.000Z"
    await poll(hass, entry, "server")

    server = device(hass, entry, SERVER_ID)
    assert server is not None
    assert server.sw_version == "1.1.0-fake"
    assert state_of(hass, "sensor.silomatic_server_version") == "1.1.0-fake"
    assert DEPRECATION not in caplog.text


async def test_devices_come_back_after_a_reload(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """A screen that is off now keeps its player for the automations that use it."""
    row = silo.add_session(device_id="tv-1", client_name="Silo TV")
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert state_of(hass, "media_player.silomatic_silo_tv") == "playing"
    known = entity_ids(hass, entry)
    silo.end_session(row["session_id"])

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert state_of(hass, "media_player.silomatic_silo_tv") == "idle"
    assert state_of(hass, "notify.silomatic_silo_tv") == "unknown"
    assert entity_ids(hass, entry) == known
    found = device(hass, entry, f"{SERVER_ID}_device_tv-1")
    assert found is not None
    assert found.name == "Silo TV (Silo)"


async def test_a_removed_device_comes_back_when_it_plays_again(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """No reload is needed, and the other devices keep their players."""
    row = silo.add_session(device_id="tv-1", client_name="Silo TV")
    silo.add_session(device_id="tv-2", client_name="Tablet")
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    # Without the history a session that is gone is held for a while.
    silo.end_session(row["session_id"])
    silo.add_history(row)
    await poll(hass, entry)
    assert state_of(hass, "media_player.silomatic_silo_tv") == "idle"
    found = device(hass, entry, f"{SERVER_ID}_device_tv-1")
    assert found is not None

    dr.async_get(hass).async_remove_device(found.id)
    await hass.async_block_till_done()
    await poll(hass, entry)
    assert hass.states.get("media_player.silomatic_silo_tv") is None
    assert hass.states.get("notify.silomatic_silo_tv") is None
    assert state_of(hass, "media_player.silomatic_tablet") == "playing"

    silo.add_session(device_id="tv-1", client_name="Silo TV")
    await poll(hass, entry)
    await hass.async_block_till_done()

    assert state_of(hass, "media_player.silomatic_silo_tv") == "playing"
    assert hass.states.get("notify.silomatic_silo_tv") is not None
    assert device(hass, entry, f"{SERVER_ID}_device_tv-1") is not None


async def test_a_deleted_profile_leaves_with_the_next_start(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Its entities would stay unavailable for ever otherwise."""
    kids = silo.add_profile("Kids")
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert "media_player.silomatic_kids" in entity_ids(hass, entry)
    silo.profiles[silo.owner["id"]].remove(kids)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    found = entity_ids(hass, entry)
    assert "media_player.silomatic_kids" not in found
    assert "notify.silomatic_kids" not in found
    assert "media_player.silomatic_marta" in found


async def test_an_unread_directory_removes_nobody(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """A profile that could not be read is not a profile that was deleted."""
    silo.add_user("ines", profiles=("Ines",))
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert "media_player.silomatic_ines" in entity_ids(hass, entry)
    silo.fail("/admin/users/*/profiles", 503)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert "media_player.silomatic_ines" in entity_ids(hass, entry)
