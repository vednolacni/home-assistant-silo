"""Watch time and plays of today, for the server and for each profile."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest

from tests.fake_silo import MONITOR_SCOPES, FakeSilo
from tests.ha.conftest import (
    Clock,
    attributes,
    connect,
    entity_ids,
    lifecycle,
    make_entry,
    poll,
    setup_entry,
    silomatic_timers,
    state_of,
    wait_for,
)

TIME = "sensor.silomatic_watch_time_today"
PLAYS = "sensor.silomatic_plays_today"
MARTA_TIME = "sensor.silomatic_marta_watch_time_today"
MARTA_PLAYS = "sensor.silomatic_marta_plays_today"
PEOPLE = "/admin/insights/people"
TIMER = "silomatic insights read"


async def test_the_totals_of_the_server(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    today = dt_util.now().date()
    ines = silo.add_user("ines", profiles=("Ines",))
    silo.add_viewing(today, 3600)
    silo.add_viewing(today, 1800, plays=2, user=ines)
    silo.add_viewing(today - timedelta(days=1), 7200)

    await setup_entry(hass, make_entry(silo, admin_key))

    assert float(state_of(hass, TIME)) == pytest.approx(90)
    assert float(state_of(hass, PLAYS)) == 3
    shown = attributes(hass, TIME)
    assert shown["unit_of_measurement"] == "min"
    assert shown["device_class"] == "duration"
    assert shown["state_class"] == "total"
    assert shown["last_reset"] == dt_util.start_of_local_day(today).isoformat()
    sent = silo.requests_to(PEOPLE)[-1]
    assert sent.query["tz"] == hass.config.time_zone
    assert sent.query["from_date"] == sent.query["to_date"] == today.isoformat()


async def test_sensors_of_a_profile_start_disabled(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """What one person watched is shown only when somebody asks for it."""
    silo.add_viewing(dt_util.now().date(), 1800)
    ines = silo.add_user("ines", profiles=("Ines",))
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    registry = er.async_get(hass)
    for entity_id in (MARTA_TIME, MARTA_PLAYS, "sensor.silomatic_ines_watch_time_today"):
        registered = registry.async_get(entity_id)
        assert registered is not None, entity_id
        assert registered.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        registry.async_update_entity(entity_id, disabled_by=None)

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert float(state_of(hass, MARTA_TIME)) == pytest.approx(30)
    assert float(state_of(hass, MARTA_PLAYS)) == 1
    assert attributes(hass, MARTA_TIME)["friendly_name"] == "Silo Watch time today (Marta)"
    # No row in the answer means that nothing was watched.
    assert float(state_of(hass, "sensor.silomatic_ines_watch_time_today")) == 0
    assert ines["id"]


async def test_profiles_come_and_go(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """A new one gets its sensors without a reload; a deleted one loses them with it."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    kids = silo.add_profile("Kids")

    await entry.runtime_data.server.async_refresh_directory()
    await hass.async_block_till_done()
    assert "sensor.silomatic_kids_plays_today" in entity_ids(hass, entry)

    silo.profiles[silo.owner["id"]].remove(kids)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert "sensor.silomatic_kids_plays_today" not in entity_ids(hass, entry)
    assert MARTA_PLAYS in entity_ids(hass, entry)


async def test_a_session_that_ended_is_counted_soon(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock
) -> None:
    """Two sessions that end together lead to one read."""
    await connect(hass, silo, make_entry(silo, live_key))
    rows = [silo.add_session(), silo.add_session()]
    for row in rows:
        await lifecycle(silo, "started", row)
    await wait_for(lambda: state_of(hass, "sensor.silomatic_active_streams") == "2", "the sessions")
    clock.move(100)
    silo.clear_requests()

    silo.add_viewing(dt_util.now().date(), 1200, plays=2)
    for row in rows:
        await lifecycle(silo, "stopped", row)
    await wait_for(lambda: state_of(hass, "sensor.silomatic_active_streams") == "0", "the end")
    assert silomatic_timers(hass).count(TIMER) == 1
    assert not silo.requests_to(PEOPLE)
    await clock.advance(11)

    assert len(silo.requests_to(PEOPLE)) == 1
    assert float(state_of(hass, TIME)) == pytest.approx(20)


async def test_never_more_than_one_read_a_minute(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock
) -> None:
    """The setup has just read, so this ending waits for its turn."""
    entry = await connect(hass, silo, make_entry(silo, live_key))
    row = silo.add_session()
    await lifecycle(silo, "started", row)
    await lifecycle(silo, "stopped", row)
    await wait_for(lambda: TIMER in silomatic_timers(hass), "the timer")
    silo.clear_requests()

    await clock.advance(11)
    assert not silo.requests_to(PEOPLE)
    await clock.advance(61)
    assert len(silo.requests_to(PEOPLE)) == 1

    # A read that is still planned ends with the entry.
    row = silo.add_session()
    await lifecycle(silo, "started", row)
    await lifecycle(silo, "stopped", row)
    await wait_for(lambda: TIMER in silomatic_timers(hass), "the timer")
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert silomatic_timers(hass) == []


async def test_midnight(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next read waits for the new day and not for its quarter of an hour."""
    from custom_components.silomatic import viewing_data

    today = dt_util.now().date()
    midnight = dt_util.start_of_local_day(today + timedelta(days=1))
    moment = [midnight - timedelta(seconds=100)]
    monkeypatch.setattr(
        viewing_data,
        "dt_util",
        SimpleNamespace(
            now=lambda: moment[0],
            utcnow=dt_util.utcnow,
            as_utc=dt_util.as_utc,
            start_of_local_day=dt_util.start_of_local_day,
            get_default_time_zone=dt_util.get_default_time_zone,
        ),
    )
    silo.add_viewing(today, 3600)
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    insights = entry.runtime_data.insights
    assert float(state_of(hass, TIME)) == pytest.approx(60)
    assert insights.update_interval == timedelta(seconds=105)

    moment[0] = midnight + timedelta(seconds=5)
    await poll(hass, entry, "insights")

    assert float(state_of(hass, TIME)) == 0
    assert attributes(hass, TIME)["last_reset"] == midnight.isoformat()
    assert insights.update_interval == timedelta(minutes=15)


async def test_an_outage_and_back(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """Broken statistics keep nothing else from loading."""
    silo.fail(PEOPLE, 503)
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert state_of(hass, TIME) == "unavailable"
    assert state_of(hass, "sensor.silomatic_active_streams") == "0"

    silo.clear_faults()
    await poll(hass, entry, "insights")
    assert float(state_of(hass, TIME)) == 0


async def test_who_gets_the_sensors(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The monitoring scope is enough. A server that keeps no statistics has none."""
    silo.insights_features["state"] = "disabled"
    entry = await setup_entry(hass, make_entry(silo, silo.add_key(scopes=MONITOR_SCOPES)))
    assert not {TIME, PLAYS, MARTA_TIME} & entity_ids(hass, entry)

    silo.insights_features["state"] = "available"
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert {TIME, PLAYS, MARTA_TIME} <= entity_ids(hass, entry)
