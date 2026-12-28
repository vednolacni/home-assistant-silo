"""Sensors, binary sensors and buttons."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
    UnknownUser,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest

from tests.fake_silo import MONITOR_SCOPES, FakeSilo, timestamp
from tests.ha.conftest import (
    DOMAIN,
    Clock,
    attributes,
    connect,
    entity_ids,
    make_entry,
    poll,
    setup_entry,
    state_of,
    wait_for,
)


async def press(hass: HomeAssistant, entity_id: str, context: Context | None = None) -> None:
    """Press a button, as an automation or as a user."""
    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id}, blocking=True, context=context
    )


# --------------------------------------------------------------------- sensors


async def test_sensors_of_the_server(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """The values of the server documents arrive in the right places."""
    await setup_entry(hass, make_entry(silo, admin_key))

    for key, expected in {
        "cpu_usage": 17,
        "memory_usage": 38.8,
        "disk_usage": 63.8,
        "errors_24h": 0,
        "warnings_24h": 2,
        "pending_requests": 3,
        "requests_in_progress": 2,
        "failed_requests": 1,
        "users": 1,
    }.items():
        assert float(state_of(hass, f"sensor.silomatic_{key}")) == pytest.approx(expected), key
    assert state_of(hass, "sensor.silomatic_server_version") == "1.0.0-fake"
    started = dt_util.parse_datetime(state_of(hass, "sensor.silomatic_server_started"))
    assert started == datetime(2026, 12, 1, 6, tzinfo=UTC)
    # 5476083302400 bytes, whichever unit the state is shown in.
    size = float(state_of(hass, "sensor.silomatic_library_size"))
    unit = attributes(hass, "sensor.silomatic_library_size")["unit_of_measurement"]
    factor = {"B": 1, "GB": 1e9, "GiB": 2**30, "TB": 1e12, "TiB": 2**40}[unit]
    assert size * factor == pytest.approx(5476083302400, rel=0.01)


async def test_sensors_of_the_streams(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """The counts tell how the server is used at the moment."""
    silo.add_session(effective_play_method="transcode", stream_location="remote")
    row = silo.add_session()
    entry = await setup_entry(hass, make_entry(silo, admin_key))

    assert state_of(hass, "sensor.silomatic_active_streams") == "2"
    assert state_of(hass, "sensor.silomatic_transcoding_streams") == "1"
    assert state_of(hass, "sensor.silomatic_remote_streams") == "1"
    assert len(attributes(hass, "sensor.silomatic_active_streams")["sessions"]) == 2

    silo.end_session(row["session_id"])
    silo.add_history(row)
    await poll(hass, entry)
    assert state_of(hass, "sensor.silomatic_active_streams") == "1"


async def test_sensors_of_the_library(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """Totals and the newest item of each kind, as the acting profile sees them."""
    silo.add_item("Old Harbor", added_at="2026-01-01T00:00:00.000Z")
    silo.add_item("Paper Harbor", added_at="2026-02-01T00:00:00.000Z")
    silo.add_item("Harbor Lights", kind="series")
    silo.add_item(
        "Pilot",
        kind="episode",
        series_title="Harbor Lights",
        season_number=1,
        episode_number=2,
    )
    await setup_entry(hass, make_entry(silo, admin_key))

    assert state_of(hass, "sensor.silomatic_movies") == "2"
    assert state_of(hass, "sensor.silomatic_series") == "1"
    assert state_of(hass, "sensor.silomatic_episodes") == "1"
    assert state_of(hass, "sensor.silomatic_latest_movie") == "Paper Harbor"
    assert state_of(hass, "sensor.silomatic_latest_episode") == "Harbor Lights S01E02 - Pilot"


async def test_an_empty_library(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """No movie yet is an unknown title, not a failure."""
    await setup_entry(hass, make_entry(silo, admin_key))

    assert state_of(hass, "sensor.silomatic_movies") == "0"
    assert state_of(hass, "sensor.silomatic_latest_movie") == "unknown"


async def test_traffic_sensors_start_disabled(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """They count all traffic of the host, which few people want."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    registry = er.async_get(hass)
    for key in ("network_in", "network_out"):
        registered = registry.async_get(f"sensor.silomatic_{key}")
        assert registered is not None
        assert registered.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(registered.entity_id) is None
        registry.async_update_entity(registered.entity_id, disabled_by=None)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    shown = attributes(hass, "sensor.silomatic_network_out")
    assert float(state_of(hass, "sensor.silomatic_network_out")) == pytest.approx(4.8)
    assert shown["unit_of_measurement"] == "Mbit/s"


async def test_a_server_without_requests(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """A switched-off feature gets no sensors that would stay at zero."""
    silo.request_counts["requests_enabled"] = False

    entry = await setup_entry(hass, make_entry(silo, admin_key))

    assert "sensor.silomatic_pending_requests" not in entity_ids(hass, entry)


async def test_entities_follow_an_outage(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Everything is unavailable while the server is away, and comes back by itself."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    watched = (
        "sensor.silomatic_active_streams",
        "sensor.silomatic_cpu_usage",
        "sensor.silomatic_movies",
        "media_player.silomatic_marta",
        "binary_sensor.silomatic_restart_required",
        "button.silomatic_scan_libraries",
    )
    silo.fail("*", 503)
    for name in ("sessions", "server", "library"):
        await poll(hass, entry, name)
    assert {entity_id: state_of(hass, entity_id) for entity_id in watched} == dict.fromkeys(
        watched, "unavailable"
    )

    silo.clear_faults()
    for name in ("sessions", "server", "library"):
        await poll(hass, entry, name)
    assert "unavailable" not in {state_of(hass, entity_id) for entity_id in watched}


async def test_one_failing_document_hides_nothing_else(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The host sample may break while the rest of the server is fine."""
    silo.fail("/admin/system/resources", 503)

    entry = await setup_entry(hass, make_entry(silo, admin_key))

    assert state_of(hass, "sensor.silomatic_cpu_usage") == "unavailable"
    assert state_of(hass, "sensor.silomatic_warnings_24h") == "2"
    silo.clear_faults()
    await poll(hass, entry, "server")
    assert state_of(hass, "sensor.silomatic_cpu_usage") == "17"


# -------------------------------------------------------------- binary sensors


async def test_the_live_updates_sensor(hass: HomeAssistant, silo: FakeSilo, live_key: str) -> None:
    """It follows the socket at once, in both directions."""
    await connect(hass, silo, make_entry(silo, live_key))
    sensor = "binary_sensor.silomatic_realtime"
    assert state_of(hass, sensor) == "on"

    # Without a ticket there is no new connection.
    silo.fail("/events/ws-ticket", 503)
    await silo.close_sockets(1000)
    await wait_for(lambda: state_of(hass, sensor) == "off", "the end of the connection")

    silo.clear_faults()
    await wait_for(lambda: state_of(hass, sensor) == "on", "the new connection")


async def test_a_pending_restart(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """The server says when a changed setting needs a restart, and why."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    sensor = "binary_sensor.silomatic_restart_required"
    assert state_of(hass, sensor) == "off"

    silo.server_status.update(
        restart_required=True,
        restart_required_reason="The listening port changed.",
        restart_required_reasons=["The listening port changed."],
        restart_required_at="2026-12-20T10:00:00.000Z",
    )
    await poll(hass, entry, "server")

    assert state_of(hass, sensor) == "on"
    shown = attributes(hass, sensor)
    assert shown["reason"] == "The listening port changed."
    assert shown["reasons"] == ["The listening port changed."]
    assert shown["since"] == datetime(2026, 12, 20, 10, tzinfo=UTC)


# --------------------------------------------------------------------- buttons


async def test_scan_buttons(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """One button for everything and one per library that is switched on."""
    silo.add_library("Movies", library_id="1")
    silo.add_library("TV Shows", kind="series", library_id="2")
    silo.add_library("Attic", library_id="3", enabled=False)
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert {item for item in entity_ids(hass, entry) if item.startswith("button.")} == {
        "button.silomatic_backup_now",
        "button.silomatic_scan_libraries",
        "button.silomatic_scan_library_movies",
        "button.silomatic_scan_library_tv_shows",
    }
    assert attributes(hass, "button.silomatic_scan_library_tv_shows")["library_id"] == "2"

    await press(hass, "button.silomatic_scan_library_tv_shows")
    assert silo.scans == [{"library_id": "2"}]

    silo.scans.clear()
    await press(hass, "button.silomatic_scan_libraries")
    assert silo.scans == [{"library_id": "1"}, {"library_id": "2"}]


@pytest.mark.parametrize("button", ["scan_libraries", "scan_library_movies"])
async def test_only_administrators_and_automations_scan(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, hass_admin_user: Any, button: str
) -> None:
    """A scan is work for the whole server. A user who may press a button may not start one."""
    silo.add_library("Movies", library_id="1")
    await setup_entry(hass, make_entry(silo, admin_key))
    button = f"button.silomatic_{button}"
    user = Context(user_id=hass_admin_user.id)

    await press(hass, button, user)
    assert len(silo.scans) == 1
    with pytest.raises(UnknownUser):
        await press(hass, button, Context(user_id="nobody"))
    hass_admin_user.groups = [await hass.auth.async_get_group("system-users")]
    with pytest.raises(Unauthorized):
        await press(hass, button, user)
    assert len(silo.scans) == 1

    # An automation has no user.
    await press(hass, button, Context())
    assert len(silo.scans) == 2


async def test_scan_buttons_that_cannot_work(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The error names the reason."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    with pytest.raises(ServiceValidationError) as err:
        await press(hass, "button.silomatic_scan_libraries")
    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == "no_libraries"

    silo.add_library("Movies", library_id="1")
    await entry.runtime_data.server.async_refresh_directory()
    await hass.async_block_till_done()
    silo.fail("/scan", 403)
    with pytest.raises(HomeAssistantError) as refused:
        await press(hass, "button.silomatic_scan_libraries")
    assert refused.value.translation_key == "permission_denied"


async def test_library_buttons_follow_the_directory(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, clock: Clock
) -> None:
    """A new library gets its button without a reload; the button of a lost one goes dark."""
    silo.add_library("Movies", library_id="1")
    entry = await setup_entry(hass, make_entry(silo, admin_key))

    silo.libraries.clear()
    silo.add_library("Concerts", library_id="2")
    # The directory is read every half hour.
    clock.move(1801)
    await poll(hass, entry, "server")

    assert state_of(hass, "button.silomatic_scan_library_concerts") == "unknown"
    assert state_of(hass, "button.silomatic_scan_library_movies") == "unavailable"


async def test_a_library_that_is_switched_off_keeps_its_button(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Its name in Home Assistant is still there later. Only a deleted library loses its button."""
    silo.add_library("Movies", library_id="1")
    attic = silo.add_library("Attic", library_id="2")
    concerts = silo.add_library("Concerts", library_id="3")
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    registry = er.async_get(hass)
    button = "button.silomatic_scan_library_attic"
    registry.async_update_entity(button, name="Old films")

    attic["enabled"] = False
    silo.libraries.remove(concerts)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert {item for item in entity_ids(hass, entry) if "_scan_library_" in item} == {
        "button.silomatic_scan_library_movies",
        button,
    }
    assert state_of(hass, button) == "unavailable"

    attic["enabled"] = True
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert state_of(hass, button) == "unknown"
    kept = registry.async_get(button)
    assert kept is not None
    assert kept.name == "Old films"


async def test_no_scan_buttons_for_a_scoped_key(hass: HomeAssistant, silo: FakeSilo) -> None:
    """No scope admits a scan, so there is nothing to press."""
    silo.add_library("Movies")
    key = silo.add_key(scopes=(*MONITOR_SCOPES, "catalog:read"))

    entry = await setup_entry(hass, make_entry(silo, key))

    assert not [item for item in entity_ids(hass, entry) if item.startswith("button.")]


async def test_the_newest_movie_changes_with_a_poll(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Without live updates the library is read every quarter of an hour."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    silo.add_item("Paper Harbor", added_at=timestamp())

    await poll(hass, entry, "library")

    assert state_of(hass, "sensor.silomatic_latest_movie") == "Paper Harbor"
