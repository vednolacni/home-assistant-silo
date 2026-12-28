"""Media requests: the events, the event entity and the three actions."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, Unauthorized, UnknownUser
import pytest
import voluptuous as vol

from custom_components.silomatic.diagnostics import async_get_config_entry_diagnostics
from tests.fake_silo import FakeSilo, RecordedRequest
from tests.ha.conftest import (
    DOMAIN,
    Clock,
    MockConfigEntry,
    async_capture_events,
    attributes,
    entity_ids,
    make_entry,
    poll,
    reauth_flows,
    settle,
    setup_entry,
    silomatic_tasks,
    silomatic_timers,
    state_of,
)

ENTITY = "event.silomatic_requests"
DECISIONS = ("approve_request", "decline_request")


def list_reads(silo: FakeSilo) -> list[RecordedRequest]:
    """Reads of the list of requests."""
    return silo.requests_to("/admin/requests", method="GET")


def told(events: list[Any]) -> list[tuple[str, str]]:
    """Type and title of the captured events."""
    return [(event.data["type"], event.data["title"]) for event in events]


async def act(
    hass: HomeAssistant, service: str, context: Context | None = None, **data: Any
) -> None:
    """Call an action the way an automation does, or as a user."""
    await hass.services.async_call(DOMAIN, service, data, blocking=True, context=context)


async def ask(hass: HomeAssistant, context: Context | None = None, **data: Any) -> Any:
    """Return the response of the action that lists requests."""
    return await hass.services.async_call(
        DOMAIN, "get_requests", data, blocking=True, context=context, return_response=True
    )


@pytest.fixture
async def entry(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> MockConfigEntry:
    """An entry whose key may decide requests, on a server that has none yet."""
    return await setup_entry(hass, make_entry(silo, admin_key))


# ---------------------------------------------------------------------- events


async def test_what_happens_to_a_request(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry
) -> None:
    """Every step is one event on the bus and in the entity."""
    events = async_capture_events(hass, "silomatic_event")
    assert state_of(hass, ENTITY) == "unknown"
    asked = silo.add_request("Paper Harbor", media_type="series", seasons=[2])

    for step, expected in (
        ({}, "request_submitted"),
        ({"status": "approved"}, "request_approved"),
        ({"status": "downloading"}, None),
        ({"status": "completed"}, "request_available"),
    ):
        events.clear()
        asked.update(step)
        await poll(hass, entry, "requests")
        assert [event.data["type"] for event in events] == ([expected] if expected else [])
        if expected:
            assert attributes(hass, ENTITY)["event_type"] == expected

    (event,) = events
    owner = silo.owner["id"]
    expected_data = {
        "request_id": asked["id"],
        "title": "Paper Harbor",
        "year": 2024,
        "media_type": "series",
        "seasons": [2],
        "status": "completed",
        "outcome": "active",
        "requested_by": "Marta",
        "requested_by_profile_id": silo.profiles[owner][0]["id"],
        "requested_by_user_id": owner,
    }
    assert expected_data.items() <= event.data.items()
    shown = attributes(hass, ENTITY)
    # Every user of Home Assistant can read a state, so Silo's ids of people stay out of it.
    for name in ("requested_by_profile_id", "requested_by_user_id"):
        del expected_data[name]
        assert name not in shown
    assert expected_data.items() <= shown.items()


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"outcome": "declined"}, [("request_declined", "Paper Harbor")]),
        ({"outcome": "failed"}, [("request_failed", "Paper Harbor")]),
        ({"outcome": "cancelled"}, []),
    ],
)
async def test_how_a_request_ends(
    hass: HomeAssistant,
    silo: FakeSilo,
    admin_key: str,
    change: dict[str, str],
    expected: list[tuple[str, str]],
) -> None:
    """One request more finds out what became of one that is no longer open."""
    asked = silo.add_request("Paper Harbor")
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    events = async_capture_events(hass, "silomatic_event")
    asked.update(change)
    silo.clear_requests()

    await poll(hass, entry, "requests")

    assert told(events) == expected
    assert len(list_reads(silo)) == 3


async def test_nothing_is_announced_at_the_start(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Requests that were there before are no news, neither now nor after a reload."""
    events = async_capture_events(hass, "silomatic_event")
    silo.add_request("Paper Harbor")
    silo.add_request("Granite Tide", status="approved")
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    await poll(hass, entry, "requests")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)

    assert events == []
    assert state_of(hass, ENTITY) == "unknown"


async def test_the_list_is_read_when_the_counters_change(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The counters are read every minute anyway, and mostly nothing changes."""
    silo.add_request("Paper Harbor")
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    events = async_capture_events(hass, "silomatic_event")
    silo.clear_requests()

    await poll(hass, entry, "server")
    await settle(hass)
    assert not list_reads(silo)

    silo.add_request("Granite Tide")
    await poll(hass, entry, "server")
    await settle(hass)
    assert [sent.query["view"] for sent in list_reads(silo)] == ["needs_approval", "in_progress"]
    assert told(events) == [("request_submitted", "Granite Tide")]


async def test_the_list_is_read_every_five_minutes_as_well(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, clock: Clock
) -> None:
    """One request that comes while another goes leaves the counters as they were."""
    withdrawn = silo.add_request("Paper Harbor")
    silo.add_request("Quiet Fields", outcome="cancelled")
    await setup_entry(hass, make_entry(silo, admin_key))
    events = async_capture_events(hass, "silomatic_event")
    del silo.media_requests[withdrawn["id"]]
    silo.add_request("Granite Tide")

    await clock.advance(301)

    assert told(events) == [("request_submitted", "Granite Tide")]


async def test_readings_do_not_overtake_each_other(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry
) -> None:
    """Two that are asked for at once run one after the other, and announce once."""
    events = async_capture_events(hass, "silomatic_event")
    silo.add_request("Paper Harbor")
    silo.clear_requests()

    requests = entry.runtime_data.requests
    await asyncio.gather(requests.async_refresh(), requests.async_refresh())

    views = [sent.query["view"] for sent in list_reads(silo)]
    assert views == ["needs_approval", "in_progress"] * 2
    assert told(events) == [("request_submitted", "Paper Harbor")]


async def test_a_first_reading_that_fails(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The entry loads without it, and the first one that works is the baseline."""
    events = async_capture_events(hass, "silomatic_event")
    silo.add_request("Paper Harbor")
    silo.fail("/admin/requests", 503)
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert entry.state is ConfigEntryState.LOADED

    silo.clear_faults()
    await poll(hass, entry, "requests")
    assert events == []
    silo.add_request("Granite Tide")
    await poll(hass, entry, "requests")
    assert told(events) == [("request_submitted", "Granite Tide")]


async def test_a_key_rejected_while_reading_requests(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry
) -> None:
    """This coordinator asks for a new key like the others."""
    silo.fail("/admin/requests", 401)
    await poll(hass, entry, "requests")
    assert len(reauth_flows(hass)) == 1


async def test_unloading_leaves_nothing_behind(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry
) -> None:
    """Neither the requests nor the backups are read any more."""
    assert {"silomatic requests poll", "silomatic backups poll"} <= set(silomatic_timers(hass))
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert silomatic_tasks() == []
    assert silomatic_timers(hass) == []


async def test_a_scoped_key_reads_requests_too(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """The monitoring scope is enough for the events."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    assert ENTITY in entity_ids(hass, entry)


async def test_requests_that_are_switched_off(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """No entity, and the list is never read."""
    silo.request_counts["requests_enabled"] = False
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert ENTITY not in entity_ids(hass, entry)
    assert not list_reads(silo)


async def test_the_diagnostics_name_no_request(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The coordinators are described, their titles and people are not."""
    silo.add_request("Paper Harbor")
    entry = await setup_entry(hass, make_entry(silo, admin_key))

    data = await async_get_config_entry_diagnostics(hass, entry)

    assert data["coordinators"]["requests"]["last_update_success"] is True
    assert data["coordinators"]["backups"]["last_update_success"] is True
    text = json.dumps(data, default=str).casefold()
    assert "paper harbor" not in text
    assert "marta" not in text


# --------------------------------------------------------------------- listing


async def test_listing_requests(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry
) -> None:
    """Without a view, those that await approval; nothing about servers or pictures."""
    first = silo.add_request("Paper Harbor")
    second = silo.add_request("Granite Tide")
    running = silo.add_request(
        "Northern Lights",
        status="downloading",
        download={"percent": 40, "phase": "downloading", "downloads": 1, "bytes_left": 9},
        targets=[{"id": "7"}],
    )

    assert await ask(hass) == {
        "requests": [
            {
                "request_id": item["id"],
                "title": item["title"],
                "year": 2024,
                "media_type": "movie",
                "status": "pending",
                "outcome": "active",
                "requested_by": "Marta",
                "created_at": item["created_at"],
            }
            for item in (second, first)
        ],
        "has_more": False,
    }
    (row,) = (await ask(hass, view="in_progress"))["requests"]
    assert row["request_id"] == running["id"]
    assert row["download"] == {"percent": 40, "phase": "downloading"}
    assert not {"poster_url", "targets"} & set(row)

    short = await ask(hass, limit=1)
    assert [row["request_id"] for row in short["requests"]] == [second["id"]]
    assert short["has_more"] is True


@pytest.mark.parametrize("data", [{"view": "all"}, {"limit": 0}, {"limit": 51}])
async def test_a_listing_that_cannot_be(
    hass: HomeAssistant, entry: MockConfigEntry, data: dict[str, Any]
) -> None:
    """Home Assistant refuses the call before anything is sent."""
    with pytest.raises(vol.Invalid):
        await ask(hass, **data)


# ------------------------------------------------------------------- decisions


async def test_approving_and_declining(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """The decision reaches the server, and its event follows at once."""
    movie, other = silo.add_request("Paper Harbor"), silo.add_request("Granite Tide")
    await setup_entry(hass, make_entry(silo, admin_key))
    events = async_capture_events(hass, "silomatic_event")

    await act(hass, "approve_request", request_id=movie["id"])
    assert movie["status"] == "approved"
    assert told(events) == [("request_approved", "Paper Harbor")]

    await act(hass, "decline_request", request_id=other["id"], reason="Too\nlong ")
    assert (other["outcome"], other["outcome_reason"]) == ("declined", "Too long")
    assert told(events)[1:] == [("request_declined", "Granite Tide")]


async def test_a_decision_somebody_else_made(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The error says so, and the event tells what they decided."""
    asked = silo.add_request("Paper Harbor")
    await setup_entry(hass, make_entry(silo, admin_key))
    events = async_capture_events(hass, "silomatic_event")
    asked["outcome"] = "declined"

    with pytest.raises(HomeAssistantError) as err:
        await act(hass, "approve_request", request_id=asked["id"])

    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == "media_request_already_decided"
    assert told(events) == [("request_declined", "Paper Harbor")]


@pytest.mark.parametrize("service", DECISIONS)
@pytest.mark.parametrize("request_id", ["999", "../backups"])
async def test_a_request_that_does_not_exist(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry, service: str, request_id: str
) -> None:
    """The error names the id."""
    with pytest.raises(HomeAssistantError) as err:
        await act(hass, service, request_id=request_id)
    assert err.value.translation_key == "media_request_not_found"
    assert err.value.translation_placeholders == {"request_id": request_id}


@pytest.mark.parametrize(
    ("status", "code", "key"),
    [
        (409, "capability_disabled", "media_requests_disabled"),
        (403, None, "permission_denied"),
        (503, None, "server_error"),
    ],
)
async def test_other_refusals(
    hass: HomeAssistant,
    silo: FakeSilo,
    entry: MockConfigEntry,
    status: int,
    code: str | None,
    key: str,
) -> None:
    """Each has an error that says what is wrong."""
    asked = silo.add_request()
    silo.fail("/admin/requests/*/approve", status, code=code)
    with pytest.raises(HomeAssistantError) as err:
        await act(hass, "approve_request", request_id=asked["id"])
    assert err.value.translation_key == key


async def test_keys_without_the_right(hass: HomeAssistant, silo: FakeSilo, live_key: str) -> None:
    """The scoped key lists, and nothing is sent for a decision."""
    asked = silo.add_request()
    await setup_entry(hass, make_entry(silo, live_key))
    assert len((await ask(hass))["requests"]) == 1
    silo.clear_requests()
    for service in DECISIONS:
        with pytest.raises(HomeAssistantError) as err:
            await act(hass, service, request_id=asked["id"])
        assert err.value.translation_key == "request_decisions_unavailable"
    assert not silo.requests_to("/admin/requests/*", method="POST")


async def test_a_key_that_reads_no_requests(hass: HomeAssistant, silo: FakeSilo) -> None:
    """A user's key gives a catalog and no requests."""
    key = silo.add_key(user=silo.add_user("ines", profiles=("Ines",)), scopes=("catalog:read",))
    await setup_entry(hass, make_entry(silo, key))
    with pytest.raises(HomeAssistantError) as err:
        await ask(hass)
    assert err.value.translation_key == "requests_unavailable"


async def test_a_reason_that_is_too_long(
    hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry
) -> None:
    """It is refused, not cut."""
    asked = silo.add_request()
    with pytest.raises(vol.Invalid):
        await act(hass, "decline_request", request_id=asked["id"], reason="x" * 501)
    assert asked["outcome"] == "active"


async def test_only_administrators_and_automations_read_the_list(
    hass: HomeAssistant,
    silo: FakeSilo,
    entry: MockConfigEntry,
    hass_admin_user: Any,
    hass_read_only_user: Any,
) -> None:
    """It names what everybody on the server asked for."""
    silo.add_request("Paper Harbor")
    # The reads are counted below, so nothing of the setup may be under way.
    await settle(hass)
    silo.clear_requests()

    for user_id, refusal in ((hass_read_only_user.id, Unauthorized), ("nobody", UnknownUser)):
        with pytest.raises(refusal):
            await ask(hass, Context(user_id=user_id))
    assert not list_reads(silo)

    for context in (Context(user_id=hass_admin_user.id), Context()):
        answer = await ask(hass, context)
        assert [row["title"] for row in answer["requests"]] == ["Paper Harbor"]


@pytest.mark.parametrize("service", DECISIONS)
async def test_only_administrators_and_automations_decide(
    hass: HomeAssistant,
    silo: FakeSilo,
    entry: MockConfigEntry,
    hass_admin_user: Any,
    service: str,
) -> None:
    """A user who may control everything else may not do this."""
    first, second = silo.add_request(), silo.add_request()
    admin = Context(user_id=hass_admin_user.id)

    await act(hass, service, admin, request_id=first["id"])
    with pytest.raises(UnknownUser):
        await act(hass, service, Context(user_id="nobody"), request_id=second["id"])
    hass_admin_user.groups = [await hass.auth.async_get_group("system-users")]
    with pytest.raises(Unauthorized):
        await act(hass, service, admin, request_id=second["id"])
    assert (second["status"], second["outcome"]) == ("pending", "active")

    # An automation has no user.
    await act(hass, service, Context(), request_id=second["id"])
    assert (second["status"], second["outcome"]) != ("pending", "active")
