"""Release calendars: who gets one, what is in it, and when Silo is asked."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
import json
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
import pytest

from custom_components.silomatic.diagnostics import async_get_config_entry_diagnostics
from tests.fake_silo import FakeSilo
from tests.ha.conftest import (
    DOMAIN,
    Clock,
    attributes,
    choice,
    entity_ids,
    make_entry,
    poll,
    reauth_flows,
    setup_entry,
    state_of,
)

MARTA = "calendar.silomatic_marta"


@pytest.fixture(autouse=True)
async def unload_at_the_end(hass: HomeAssistant) -> AsyncIterator[None]:
    """A calendar waits for its next event with a timer that ends with the entity."""
    yield
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


def today() -> date:
    """Today where Home Assistant is."""
    return dt_util.now().date()


def calendars(hass: HomeAssistant, entry: Any) -> set[str]:
    return {item for item in entity_ids(hass, entry) if item.startswith("calendar.")}


async def events(
    hass: HomeAssistant, start: datetime, end: datetime, entity_id: str = MARTA
) -> list[dict[str, Any]]:
    """Ask a calendar the way an automation does."""
    answer = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": entity_id,
            "start_date_time": start.isoformat(),
            "end_date_time": end.isoformat(),
        },
        blocking=True,
        return_response=True,
    )
    assert answer is not None
    return answer[entity_id]["events"]  # type: ignore[call-overload, index, return-value]


async def test_only_released_profiles_have_a_calendar(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Without a choice these are the profiles of the key's account without a PIN."""
    silo.add_profile("Kids")
    silo.add_profile("Private", has_pin=True)
    silo.add_user("ines", profiles=("Ines",))

    entry = await setup_entry(hass, make_entry(silo, admin_key))

    assert calendars(hass, entry) == {MARTA, "calendar.silomatic_kids"}
    name = attributes(hass, MARTA)["friendly_name"]
    assert name == "Silo Upcoming releases (Marta)"


async def test_a_profile_that_is_no_longer_released_loses_its_calendar(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    kids = silo.add_profile("Kids")
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert "calendar.silomatic_kids" in calendars(hass, entry)

    await hass.config_entries.async_unload(entry.entry_id)
    owner = silo.profiles[silo.owner["id"]][0]
    hass.config_entries.async_update_entry(entry, options=choice(silo.owner, owner["id"]))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert calendars(hass, entry) == {MARTA}
    assert {sent.profile_id for sent in silo.requests_to("/calendar")[-1:]} == {owner["id"]}
    assert kids["id"] != owner["id"]


@pytest.mark.parametrize("chosen", [False, True])
async def test_a_pin_that_is_set_later_closes_the_calendar(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, chosen: bool
) -> None:
    """Also when the profile was chosen while it had none."""
    marta = silo.profiles[silo.owner["id"]][0]["id"]
    options = choice(silo.owner, marta) if chosen else {}
    entry = await setup_entry(hass, make_entry(silo, admin_key, options=options))
    assert state_of(hass, MARTA) == "off"

    silo.profiles[silo.owner["id"]][0]["has_pin"] = True
    await poll(hass, entry, "calendar")

    assert state_of(hass, MARTA) == "unavailable"


async def test_a_scoped_key_has_none(hass: HomeAssistant, silo: FakeSilo, live_key: str) -> None:
    entry = await setup_entry(hass, make_entry(silo, live_key))

    assert calendars(hass, entry) == set()
    assert entry.runtime_data.calendar is None


@pytest.mark.parametrize(
    ("option", "expected"),
    [
        # Chosen in the account that browses. Here the profiles without a PIN count.
        ("dashboard_profiles", {"calendar.silomatic_ines"}),
        ("calendar_profiles", {"calendar.silomatic_private"}),
    ],
)
async def test_another_account_has_a_choice_of_its_own(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, option: str, expected: set[str]
) -> None:
    ines = silo.add_user("ines", profiles=("Ines",))
    private = silo.add_profile("Private", user=ines, has_pin=True)["id"]
    chosen = [silo.profiles[silo.owner["id"]][0]["id"], private]
    account = ines if option == "calendar_profiles" else silo.owner
    options = choice(account, *chosen, with_pin=[private], option=option)

    entry = await setup_entry(
        hass, make_entry(silo, live_key, silo.add_key(user=ines), options=options)
    )

    assert calendars(hass, entry) == expected


async def test_two_keys_of_one_account_share_the_choice_for_the_dashboard(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, admin_key: str
) -> None:
    """An option that was stored for another account before counts no more."""
    kids = silo.add_profile("Kids")["id"]
    owner = silo.profiles[silo.owner["id"]][0]["id"]
    options = choice(silo.owner, kids) | choice(silo.owner, owner, option="calendar_profiles")

    entry = await setup_entry(hass, make_entry(silo, live_key, admin_key, options=options))

    assert calendars(hass, entry) == {"calendar.silomatic_kids"}


async def test_the_next_release_is_the_state(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    soon = dt_util.utcnow().replace(microsecond=0) + timedelta(hours=1)
    silo.add_release("Granite Tide", today() + timedelta(days=9), kind="movie", badges=["digital"])
    silo.add_release(
        "Harbor Lights",
        soon,
        episode_title="Pilot",
        season_number=1,
        episode_number=1,
        badges=["series_premiere"],
        watched=True,
    )
    entry = await setup_entry(hass, make_entry(silo, admin_key))

    assert state_of(hass, MARTA) == "off"
    shown = attributes(hass, MARTA)
    assert shown["message"] == "Harbor Lights S01E01 · Pilot"
    assert shown["description"] == "Series premiere, Watched"
    assert shown["all_day"] is False

    silo.releases[-1]["air_at"] = (soon - timedelta(minutes=70)).strftime("%Y-%m-%dT%H:%M:%SZ")
    await poll(hass, entry, "calendar")
    assert state_of(hass, MARTA) == "on"


async def test_descriptions_speak_the_language_of_home_assistant(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    hass.config.language = "sl"
    silo.add_release("Granite Tide", today() + timedelta(days=1), kind="movie", badges=["digital"])

    await setup_entry(hass, make_entry(silo, admin_key))

    assert attributes(hass, MARTA)["description"] == "Digitalna izdaja"


async def test_near_days_are_answered_from_memory(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    day = today()
    silo.add_release("Granite Tide", day + timedelta(days=2), kind="movie")
    await setup_entry(hass, make_entry(silo, admin_key))
    silo.clear_requests()

    start = dt_util.start_of_local_day(day)
    (found,) = await events(hass, start, start + timedelta(days=20))

    assert found["summary"] == "Granite Tide"
    assert found["start"] == (day + timedelta(days=2)).isoformat()
    assert found["end"] == (day + timedelta(days=3)).isoformat()
    assert silo.requests == []


async def test_other_days_are_read_on_demand_and_kept_for_five_minutes(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, clock: Clock
) -> None:
    past = today() - timedelta(days=60)
    silo.add_release("Granite Tide", past, kind="movie")
    await setup_entry(hass, make_entry(silo, admin_key))
    silo.clear_requests()
    start = dt_util.start_of_local_day(past - timedelta(days=10))
    end = start + timedelta(days=40)

    assert [item["summary"] for item in await events(hass, start, end)] == ["Granite Tide"]
    reads = len(silo.requests_to("/calendar"))
    assert reads in (2, 3)
    await events(hass, start, end)
    assert len(silo.requests_to("/calendar")) == reads

    clock.move(301)
    await events(hass, start, end)
    assert len(silo.requests_to("/calendar")) == 2 * reads


async def test_a_long_span_is_bounded(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    await setup_entry(hass, make_entry(silo, admin_key))
    silo.clear_requests()
    start = dt_util.start_of_local_day(today())

    await events(hass, start, start + timedelta(days=360))
    assert 12 <= len(silo.requests_to("/calendar")) <= 14

    silo.clear_requests()
    with pytest.raises(HomeAssistantError) as refused:
        await events(hass, start, start + timedelta(days=800))
    assert refused.value.translation_key == "calendar_span_too_long"
    assert silo.requests == []


async def test_a_failing_read_on_demand_is_an_error(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    await setup_entry(hass, make_entry(silo, admin_key))
    silo.fail("/calendar", 503)
    start = dt_util.start_of_local_day(today() - timedelta(days=90))

    with pytest.raises(HomeAssistantError) as failed:
        await events(hass, start, start + timedelta(days=7))

    assert failed.value.translation_key == "calendar_failed"
    # The kept days do not need the server.
    assert state_of(hass, MARTA) == "off"


async def test_a_server_that_is_gone_is_not_named(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Neither to whoever looks at the calendar nor in the log."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    address = silo.url.removeprefix("http://")
    await silo.close()
    start = dt_util.start_of_local_day(today() - timedelta(days=90))

    with pytest.raises(HomeAssistantError) as failed:
        await events(hass, start, start + timedelta(days=7))
    await poll(hass, entry, "calendar")

    assert failed.value.translation_key == "calendar_failed"
    error = (failed.value.translation_placeholders or {})["error"]
    assert error.startswith("GET /calendar failed: ")
    assert "127.0.0.1" not in error
    logged = [record.getMessage() for record in caplog.records if record.levelno > logging.DEBUG]
    assert any("Error fetching silomatic calendar data" in text for text in logged)
    assert not [text for text in logged if address in text or "Cannot connect" in text]


async def test_an_outage_and_back(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, clock: Clock
) -> None:
    """A calendar is no reason to fail the setup, and it recovers by itself."""
    silo.fail("/calendar", 503)
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert entry.state is ConfigEntryState.LOADED
    assert state_of(hass, MARTA) == "unavailable"
    assert state_of(hass, "sensor.silomatic_movies") == "0"

    silo.clear_faults()
    await clock.advance(302)

    assert state_of(hass, MARTA) == "off"
    assert entry.runtime_data.calendar.update_interval == timedelta(hours=1)


async def test_a_rejected_key_asks_for_a_new_one(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    silo.fail("/calendar", 401)

    await poll(hass, entry, "calendar")

    assert len(reauth_flows(hass)) == 1


async def test_diagnostics_do_not_name_what_a_profile_follows(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    silo.add_release("Paper Harbor", today(), kind="movie")
    entry = await setup_entry(hass, make_entry(silo, admin_key))

    data = await async_get_config_entry_diagnostics(hass, entry)

    assert data["coordinators"]["calendar"]["last_update_success"] is True
    assert data["coordinators"]["insights"]["last_update_success"] is True
    assert "Paper Harbor" not in json.dumps(data)
