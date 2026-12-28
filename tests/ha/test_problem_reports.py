"""The sensor that counts the open problem reports of viewers."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from tests.fake_silo import FakeSilo
from tests.ha.conftest import attributes, entity_ids, make_entry, poll, setup_entry, state_of

SENSOR = "sensor.silomatic_open_problem_reports"


async def test_open_reports_are_counted(hass: HomeAssistant, silo: FakeSilo, live_key: str) -> None:
    """The monitoring scope is enough, and the poll of the server brings the news."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    assert state_of(hass, SENSOR) == "2"
    assert "unit_of_measurement" not in attributes(hass, SENSOR)

    silo.issue_counts["open"] = 0
    silo.clear_requests()
    await poll(hass, entry, "server")

    assert state_of(hass, SENSOR) == "0"
    assert len(silo.requests_to("/admin/issues/counts")) == 1


async def test_no_sensor_while_reports_are_switched_off(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """A count that can never change is no use."""
    silo.issue_counts["enabled"] = False
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert SENSOR not in entity_ids(hass, entry)


async def test_no_sensor_without_the_right(hass: HomeAssistant, silo: FakeSilo) -> None:
    """A user's key does not count the reports of others."""
    key = silo.add_key(user=silo.add_user("ines", profiles=("Ines",)), scopes=("catalog:read",))
    entry = await setup_entry(hass, make_entry(silo, key))
    assert SENSOR not in entity_ids(hass, entry)


async def test_a_count_that_cannot_be_read(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The last count stays, and the other sensors of the server go on."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    silo.fail("/admin/issues/counts", 503)
    silo.issue_counts["open"] = 5
    await poll(hass, entry, "server")
    assert state_of(hass, SENSOR) == "2"
    assert state_of(hass, "sensor.silomatic_cpu_usage") == "17"
