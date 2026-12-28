"""The backups of the server: two entities, a button and how often they are read."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.util import dt as dt_util
import pytest

from tests.fake_silo import FakeSilo, RecordedRequest
from tests.ha.conftest import (
    DOMAIN,
    Clock,
    MockConfigEntry,
    attributes,
    entity_ids,
    make_entry,
    poll,
    setup_entry,
    state_of,
)

LAST = "sensor.silomatic_last_backup"
PROBLEM = "binary_sensor.silomatic_backup_problem"
BUTTON = "button.silomatic_backup_now"
ENTITIES = {LAST, PROBLEM, BUTTON}


async def press(hass: HomeAssistant, context: Context | None = None) -> None:
    """Press the button, as an automation or as a user."""
    await hass.services.async_call(
        "button", "press", {"entity_id": BUTTON}, blocking=True, context=context
    )


def starts(silo: FakeSilo) -> list[RecordedRequest]:
    """Attempts to start a backup."""
    return silo.requests_to("/admin/backups", method="POST")


@pytest.fixture
async def entry(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, clock: Clock
) -> MockConfigEntry:
    """An entry whose key may look after the backups, with the clock in hand."""
    return await setup_entry(hass, make_entry(silo, admin_key))


async def test_a_server_whose_backups_are_fine(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """When the last one succeeded, and nothing to worry about."""
    finished = datetime(2026, 12, 20, 3, 4, tzinfo=UTC)
    assert dt_util.parse_datetime(state_of(hass, LAST)) == finished
    assert state_of(hass, PROBLEM) == "off"
    shown = attributes(hass, PROBLEM)
    assert shown["warnings"] == []
    assert shown["last_run_status"] == "complete"
    assert shown["last_run_finished"] == finished


async def test_only_an_unscoped_administrator_key_shows_them(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """No scope admits the backups."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    assert not ENTITIES & entity_ids(hass, entry)
    assert entry.runtime_data.backups is None


@pytest.mark.parametrize(
    ("change", "state"),
    [
        ({"warnings": [{"code": "no_recent_backup", "message": "/srv/backups is empty"}]}, "on"),
        ({"last_run": {"kind": "nightly", "status": "failed"}}, "on"),
        ({"last_run": {"kind": "nightly", "status": "interrupted"}}, "on"),
        # An administrator switched them off, which is no problem.
        (
            {
                "enabled": False,
                "warnings": [
                    {"code": "disabled", "message": "off"},
                    {"code": "no_recent_backup", "message": "none"},
                ],
            },
            "off",
        ),
    ],
)
async def test_what_counts_as_a_problem(
    hass: HomeAssistant,
    silo: FakeSilo,
    entry: MockConfigEntry,
    change: dict[str, Any],
    state: str,
) -> None:
    """The codes are shown whatever they mean, the server's texts are not."""
    silo.backups.update(change)
    await poll(hass, entry, "backups")
    assert state_of(hass, PROBLEM) == state
    codes = [warning["code"] for warning in change.get("warnings", [])]
    assert attributes(hass, PROBLEM)["warnings"] == codes
    assert "/srv/backups" not in str(attributes(hass, PROBLEM))


async def test_a_server_that_never_made_a_backup(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry
) -> None:
    """There is no time to show."""
    del silo.backups["last_success_at"], silo.backups["last_run"]
    await poll(hass, entry, "backups")
    assert state_of(hass, LAST) == "unknown"
    assert "last_run_status" not in attributes(hass, PROBLEM)


async def test_the_button_starts_a_backup_and_follows_it(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry, clock: Clock
) -> None:
    """Every minute while the server is at work, then every half hour again."""
    backups = entry.runtime_data.backups
    assert backups.update_interval == timedelta(minutes=30)

    await press(hass)

    assert len(starts(silo)) == 1
    assert silo.backups["busy"] is True
    assert backups.update_interval == timedelta(minutes=1)

    before = state_of(hass, LAST)
    silo.finish_backup()
    await clock.advance(61)
    assert state_of(hass, LAST) != before
    assert backups.update_interval == timedelta(minutes=30)


async def test_a_backup_that_never_ends_is_not_followed_for_ever(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry, clock: Clock
) -> None:
    """After an hour the reading goes back to its usual pace."""
    await press(hass)
    clock.move(3601)
    await poll(hass, entry, "backups")
    assert entry.runtime_data.backups.update_interval == timedelta(minutes=30)


async def test_a_backup_that_is_already_running(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry
) -> None:
    """The error says so, and the running one is followed from now on."""
    silo.backups["busy"] = True
    with pytest.raises(HomeAssistantError) as err:
        await press(hass)
    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == "backup_running"
    assert entry.runtime_data.backups.update_interval == timedelta(minutes=1)


@pytest.mark.parametrize(
    ("status", "code", "warnings", "key"),
    [
        (409, "conflict", ["key_not_confirmed"], "backup_refused"),
        (409, "capability_not_configured", [], "backup_refused"),
        (403, None, [], "permission_denied"),
        (503, None, [], "server_error"),
    ],
)
async def test_other_refusals(
    hass: HomeAssistant,
    silo: FakeSilo,
    entry: MockConfigEntry,
    status: int,
    code: str | None,
    warnings: list[str],
    key: str,
) -> None:
    """A server that will not make backups does not claim that one is running."""
    silo.backups["warnings"] = [{"code": warning, "message": ""} for warning in warnings]
    silo.fail("/admin/backups", status, code=code, method="POST")
    with pytest.raises(HomeAssistantError) as err:
        await press(hass)
    assert err.value.translation_key == key


async def test_only_administrators_and_automations_start_one(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry, hass_admin_user: Any
) -> None:
    """Somebody who may press every other button may not press this one."""
    user = Context(user_id=hass_admin_user.id)
    await press(hass, user)
    assert len(starts(silo)) == 1
    silo.finish_backup()

    hass_admin_user.groups = [await hass.auth.async_get_group("system-users")]
    with pytest.raises(Unauthorized):
        await press(hass, user)
    assert len(starts(silo)) == 1

    await press(hass, Context())
    assert len(starts(silo)) == 2


async def test_backups_that_cannot_be_read(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry
) -> None:
    """Only these three go dark."""
    silo.fail("/admin/backups", 503)
    await poll(hass, entry, "backups")
    assert {state_of(hass, entity_id) for entity_id in ENTITIES} == {"unavailable"}
    assert state_of(hass, "sensor.silomatic_cpu_usage") == "17"
