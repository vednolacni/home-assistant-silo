"""Setting up, unloading, reloading and removing a config entry."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util
import pytest

from custom_components.silomatic import async_remove_config_entry_device
from tests.fake_silo import MONITOR_SCOPES, FakeSilo
from tests.ha.conftest import (
    DOMAIN,
    LIVE_SCOPES,
    SERVER_ID,
    Clock,
    async_fire_time_changed,
    connect,
    entity_ids,
    lifecycle,
    make_entry,
    reauth_flows,
    settle,
    setup_entry,
    silomatic_tasks,
    silomatic_timers,
    state_of,
    wait_for,
)

# ------------------------------------------------------------- what a key gives

SESSIONS = {
    "media_player.silomatic_marta",
    "notify.silomatic_all_screens",
    "notify.silomatic_marta",
    "event.silomatic_playback",
    "sensor.silomatic_active_streams",
    "sensor.silomatic_cpu_usage",
    "sensor.silomatic_pending_requests",
    "binary_sensor.silomatic_restart_required",
}
CATALOG = {"event.silomatic_library", "sensor.silomatic_movies", "sensor.silomatic_latest_movie"}
LIVE = {"binary_sensor.silomatic_realtime"}
SERVER_ADMIN = {"button.silomatic_scan_libraries", "sensor.silomatic_library_size"}


@pytest.mark.parametrize(
    ("kinds", "present", "absent"),
    [
        pytest.param(("admin",), SESSIONS | CATALOG | SERVER_ADMIN, LIVE, id="administrator"),
        pytest.param(("monitor",), SESSIONS | LIVE, CATALOG | SERVER_ADMIN, id="monitoring"),
        pytest.param(("user",), CATALOG | LIVE, SESSIONS | SERVER_ADMIN, id="user"),
        pytest.param(("admin", "live"), SESSIONS | CATALOG | SERVER_ADMIN | LIVE, set(), id="two"),
    ],
)
async def test_entities_follow_what_the_keys_can_do(
    hass: HomeAssistant,
    silo: FakeSilo,
    kinds: tuple[str, ...],
    present: set[str],
    absent: set[str],
) -> None:
    """Each kind of key loads and gets the entities it can feed, and no others."""
    viewer = silo.add_user("ines", profiles=("Ines",))
    make = {
        "admin": lambda: silo.add_key(),
        "monitor": lambda: silo.add_key(scopes=MONITOR_SCOPES),
        "live": lambda: silo.add_key(scopes=LIVE_SCOPES),
        "user": lambda: silo.add_key(user=viewer, scopes=("catalog:read",)),
    }
    entry = await setup_entry(hass, make_entry(silo, *(make[kind]() for kind in kinds)))

    assert entry.state is ConfigEntryState.LOADED
    found = entity_ids(hass, entry)
    assert present <= found, f"missing: {sorted(present - found)}"
    assert not absent & found, f"unexpected: {sorted(absent & found)}"


async def test_a_server_with_a_name_has_it_in_its_entity_ids(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Two servers must not fight over the same ids."""
    entry = await setup_entry(hass, make_entry(silo, admin_key, title="Holiday Home"))

    assert "sensor.silomatic_holiday_home_active_streams" in entity_ids(hass, entry)
    assert "media_player.silomatic_holiday_home_marta" in entity_ids(hass, entry)


# ------------------------------------------------------------- unload and reload


async def assert_quiet(hass: HomeAssistant, silo: FakeSilo) -> None:
    """Nothing of the integration is left: no task, no timer, no socket."""
    assert silomatic_tasks() == []
    assert silomatic_timers(hass) == []
    await wait_for(lambda: not silo.open_sockets, "the socket to close")


async def test_unload_leaves_nothing_behind(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """The socket, the polling and the entities end with the entry."""
    entry = await connect(hass, silo, make_entry(silo, live_key))
    # Without this the checks below could pass because they see nothing at all.
    assert silomatic_tasks()
    assert silomatic_timers(hass)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    assert state_of(hass, "sensor.silomatic_active_streams") == "unavailable"
    await assert_quiet(hass, silo)


async def test_unload_cancels_a_scheduled_flush(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """A catalog change waits 15 seconds, and the entry may be gone by then."""
    entry = await connect(hass, silo, make_entry(silo, live_key))
    await silo.emit("catalog", "catalog.item.changed", {"content_id": "m1", "change": "added"})
    await wait_for(lambda: "silomatic library flush" in silomatic_timers(hass), "the flush timer")

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    await assert_quiet(hass, silo)


async def test_unload_cancels_a_scheduled_read(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """A frame that asks for a new list waits for the cooldown of the last read."""
    entry = await connect(hass, silo, make_entry(silo, live_key))
    await silo.emit("sessions", "sessions.replaced")
    await wait_for(lambda: "silomatic sessions reread" in silomatic_timers(hass), "the read timer")

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    await assert_quiet(hass, silo)


async def test_unload_during_a_flush(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock
) -> None:
    """A flush that is cut off must not plan the next one on its way out."""
    entry = await connect(hass, silo, make_entry(silo, live_key))
    await silo.emit("catalog", "catalog.item.changed", {"content_id": "m1", "change": "added"})
    await wait_for(lambda: "silomatic library flush" in silomatic_timers(hass), "the flush timer")
    silo.clear_requests()
    silo.stall("/user/libraries")
    clock.run_timers(15)
    await silo.wait_until(lambda: bool(silo.requests_to("/user/libraries")), what="the flush")
    assert "silomatic library refresh" in silomatic_tasks()
    # A change that comes in meanwhile would get a flush of its own.
    await silo.emit("catalog", "catalog.item.changed", {"content_id": "m2", "change": "added"})

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    await assert_quiet(hass, silo)
    silo.release()


async def test_reload_starts_afresh(hass: HomeAssistant, silo: FakeSilo, live_key: str) -> None:
    """A reload with timers waiting ends with one set of everything."""
    entry = await connect(hass, silo, make_entry(silo, live_key))
    before = entry.runtime_data
    known = entity_ids(hass, entry)
    await silo.emit("catalog", "catalog.item.changed", {"content_id": "m1", "change": "added"})
    await silo.emit("sessions", "sessions.replaced")
    await wait_for(
        lambda: (
            {"silomatic library flush", "silomatic sessions reread"} <= set(silomatic_timers(hass))
        ),
        "both timers",
    )

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not before
    assert "silomatic library flush" not in silomatic_timers(hass)
    await wait_for(lambda: entry.runtime_data.realtime_connected, "the new socket")
    await wait_for(lambda: len(silo.open_sockets) == 1, "the old socket to close")
    assert silomatic_tasks().count("silomatic events socket") == 1
    assert entity_ids(hass, entry) == known
    assert state_of(hass, "sensor.silomatic_active_streams") == "0"


# --------------------------------------------------------------- failing setups


async def test_a_server_that_is_down_is_tried_again(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Home Assistant retries by itself and the entry loads once Silo answers."""
    silo.fail("*", 503)
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.error_reason_translation_key == "setup_cannot_connect"
    # Home Assistant writes the reason to its log, so it does not name the server.
    told = f"{entry.reason} {entry.error_reason_translation_placeholders}"
    assert "127.0.0.1" not in told
    assert silo.url.rpartition(":")[2] not in told

    silo.clear_faults()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=60))

    await wait_for(lambda: entry.state is ConfigEntryState.LOADED, "the entry to load")
    assert not reauth_flows(hass)


async def test_a_setup_that_fails_late_leaves_no_timer(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """The library is read last, when the other coordinators exist already."""
    silo.fail("/user/libraries", 503)

    entry = await setup_entry(hass, make_entry(silo, live_key))

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert silomatic_tasks() == []
    assert silomatic_timers(hass) == []
    assert not silo.sockets


async def test_a_rejected_key_asks_for_a_new_one(hass: HomeAssistant, silo: FakeSilo) -> None:
    """A key the server does not know leads to the reauthentication flow."""
    entry = await setup_entry(hass, make_entry(silo, "sa_fake_unknown"))

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.error_reason_translation_key == "setup_invalid_auth"
    (flow,) = reauth_flows(hass)
    assert flow["step_id"] == "reauth_confirm"
    assert flow["context"]["entry_id"] == entry.entry_id


async def test_a_key_that_can_do_nothing_fails_setup(hass: HomeAssistant, silo: FakeSilo) -> None:
    """A valid key without sessions and catalog has nothing to offer."""
    viewer = silo.add_user("ines", profiles=("Ines",))
    key = silo.add_key(user=viewer, scopes=("requests",))

    entry = await setup_entry(hass, make_entry(silo, key))

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.error_reason_translation_key == "setup_insufficient_permissions"
    assert len(reauth_flows(hass)) == 1


async def test_something_else_at_the_address(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Another web server on the address is told apart from a server that is down."""
    silo.respond("/system/info", "<html>hello</html>")

    entry = await setup_entry(hass, make_entry(silo, admin_key))

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.error_reason_translation_key == "setup_not_silo"


# ------------------------------------------------------------ changes of access


async def test_a_change_of_access_reloads_once_in_a_while(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The rights are probed again, but a server that keeps saying so is not followed."""
    entry = await connect(hass, silo, make_entry(silo, live_key))
    first = entry.runtime_data

    await silo.open_sockets[0].access_changed()
    await wait_for(
        lambda: (
            entry.state is ConfigEntryState.LOADED
            and entry.runtime_data is not first
            and entry.runtime_data.realtime_connected
        ),
        "the reload",
    )
    second = entry.runtime_data
    await wait_for(lambda: len(silo.open_sockets) == 1, "one socket")

    await silo.open_sockets[0].access_changed()
    await wait_for(lambda: "again, shortly after the last reload" in caplog.text, "the warning")
    await hass.async_block_till_done()
    assert entry.runtime_data is second

    # The loop connects again by itself. Five minutes later the next change counts.
    await wait_for(lambda: len(silo.open_sockets) == 1, "the socket to come back")
    clock.move(301)
    await silo.open_sockets[0].access_changed()
    await wait_for(
        lambda: entry.state is ConfigEntryState.LOADED and entry.runtime_data is not second,
        "the second reload",
    )


async def test_a_key_revoked_while_connected_asks_for_a_new_one(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """The close code of the socket says it before any poll does."""
    entry = await connect(hass, silo, make_entry(silo, live_key))

    await silo.revoke_key(live_key)

    await wait_for(lambda: reauth_flows(hass), "the reauthentication flow")
    await hass.async_block_till_done()
    assert reauth_flows(hass)[0]["context"]["entry_id"] == entry.entry_id


# -------------------------------------------------------------- removing things


async def test_removing_the_entry_deletes_the_created_key(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, live_key: str
) -> None:
    """The key the config flow made goes, the user's own stays."""
    created = silo.keys[live_key].key_id
    entry = await connect(hass, silo, make_entry(silo, admin_key, live_key, created_key_id=created))

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert live_key not in silo.keys
    assert admin_key in silo.keys
    (request,) = silo.requests_to("/admin/api-keys/*", method="DELETE")
    assert request.bearer == admin_key
    await assert_quiet(hass, silo)


@pytest.mark.parametrize(("status", "warns"), [(404, False), (503, True)])
async def test_removing_the_entry_when_the_key_cannot_be_deleted(
    hass: HomeAssistant,
    silo: FakeSilo,
    admin_key: str,
    caplog: pytest.LogCaptureFixture,
    status: int,
    warns: bool,
) -> None:
    """A key that is gone already is fine; one that stays is worth a warning."""
    silo.fail("/admin/api-keys/*", status, method="DELETE")
    entry = await setup_entry(hass, make_entry(silo, admin_key, created_key_id="4711"))

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert not hass.config_entries.async_entries(DOMAIN)
    warnings = [
        record
        for record in caplog.records
        if record.name == "custom_components.silomatic" and record.levelno >= logging.WARNING
    ]
    assert bool(warnings) is warns


async def test_an_entry_without_a_created_key_deletes_nothing(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, live_key: str
) -> None:
    """A second key the user entered belongs to the user."""
    entry = await setup_entry(hass, make_entry(silo, admin_key, live_key))

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert live_key in silo.keys
    assert not silo.requests_to("/admin/api-keys/*", method="DELETE")


async def test_only_playback_devices_can_be_removed(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """The server's own device would come back at once."""
    entry = await connect(hass, silo, make_entry(silo, live_key))
    await lifecycle(silo, "started", silo.add_session(device_id="tv-1", client_name="Silo TV"))
    registry = dr.async_get(hass)

    def devices() -> dict[bool, dr.DeviceEntry]:
        return {
            (DOMAIN, SERVER_ID) in device.identifiers: device
            for device in dr.async_entries_for_config_entry(registry, entry.entry_id)
        }

    await wait_for(lambda: len(devices()) == 2, "the playback device")
    await hass.async_block_till_done()
    assert await async_remove_config_entry_device(hass, entry, devices()[False]) is True
    assert await async_remove_config_entry_device(hass, entry, devices()[True]) is False


# ---------------------------------------------------------------- http to https


class TlsSession:
    """Reach a fake over https, which it cannot serve itself.

    Stands in for Home Assistant's shared session. An https address is asked
    for over plain http.
    """

    def __init__(self, session: Any) -> None:
        """Wrap the real session."""
        self._session = session

    def request(self, method: str, url: str, **options: Any) -> Any:
        """Make the call."""
        return self._session.request(method, url.replace("https://", "http://", 1), **options)


async def test_a_move_to_https_is_stored(
    hass: HomeAssistant, silo: FakeSilo, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A proxy that sends http to https is followed once and then left out.

    The key is an unscoped one, which opens no socket: the wrapped session
    only stands in for plain requests.
    """
    import custom_components.silomatic as package

    async with FakeSilo() as plain:
        key = silo.add_key()
        address = silo.url.replace("http://", "https://", 1)
        plain.redirect_to = address
        monkeypatch.setattr(
            package,
            "async_get_clientsession",
            lambda hass, **options: TlsSession(async_get_clientsession(hass, **options)),
        )

        entry = await setup_entry(hass, make_entry(plain, key))

        assert entry.state is ConfigEntryState.LOADED
        assert entry.data[CONF_URL] == address
        assert entry.unique_id == SERVER_ID
        # Only the document that needs no key was asked for over http.
        assert [(request.path, request.bearer) for request in plain.requests] == [
            ("/system/info", None)
        ]
        await settle(hass)
        assert await hass.config_entries.async_unload(entry.entry_id)
