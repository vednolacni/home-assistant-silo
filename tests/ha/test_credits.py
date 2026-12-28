"""The event that the end credits begin."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
import pytest

from tests.fake_silo import MONITOR_SCOPES, FakeSilo, timestamp
from tests.ha.conftest import (
    Clock,
    MockConfigEntry,
    async_capture_events,
    attributes,
    connect,
    lifecycle,
    make_entry,
    poll,
    session_reads,
    settle,
    setup_entry,
    silomatic_timers,
    state_of,
    wait_for,
)

PLAYBACK = "event.silomatic_playback"
PLAYER = "media_player.silomatic_marta"
TIMER = "silomatic credits timer"
START = 5000
#: Longest wait in seconds for a read of the sessions that was asked for.
REREAD_LIMIT = 11


def at(position: float) -> dict[str, Any]:
    """Members of a session that was measured just now."""
    return {"position_seconds": position, "position_updated_at": timestamp()}


def credits_events(events: list[Any]) -> list[Any]:
    return [event.data for event in events if event.data["type"] == "credits_started"]


@pytest.fixture
async def live(hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock) -> MockConfigEntry:
    """An entry with live updates, and a movie whose file has a marker of its own."""
    silo.add_marked_item(
        "Granite Tide", content_id="m1", credits_start=4000, versions={"70": START}
    )
    return await connect(hass, silo, make_entry(silo, live_key))


async def test_the_moment_is_announced_once(
    hass: HomeAssistant, silo: FakeSilo, live: MockConfigEntry, clock: Clock
) -> None:
    """On the bus and in the event entity, without any news from the player."""
    events = async_capture_events(hass, "silomatic_event")
    row = silo.add_session(media_item_id="m1", media_file_id="70", **at(START - 30))
    await lifecycle(silo, "started", row)
    await wait_for(lambda: TIMER in silomatic_timers(hass), "the timer")

    await clock.advance(20)
    assert credits_events(events) == []
    # The timer still needs its whole delay, see ``Clock.run_timers``.
    await clock.advance(31)

    (data,) = credits_events(events)
    assert data["credits_start"] == START
    assert data["session_id"] == row["session_id"]
    assert data["content_id"] == "m1"
    assert data["profile_name"] == "Marta"
    assert data["config_entry_id"] == live.entry_id
    assert data["position"] >= START - 1
    shown = attributes(hass, PLAYBACK)
    assert shown["event_type"] == "credits_started"
    assert shown["credits_start"] == START

    row.update(at(START + 40))
    await poll(hass, live)
    assert len(credits_events(events)) == 1
    assert len(silo.requests_to("/catalog/items/m1")) == 1


async def test_a_pause_takes_the_timer_away(
    hass: HomeAssistant, silo: FakeSilo, live: MockConfigEntry, clock: Clock
) -> None:
    events = async_capture_events(hass, "silomatic_event")
    row = silo.add_session(media_item_id="m1", media_file_id="70", **at(START - 20))
    await lifecycle(silo, "started", row)
    await wait_for(lambda: TIMER in silomatic_timers(hass), "the timer")

    await lifecycle(silo, "paused", row)
    await wait_for(lambda: state_of(hass, PLAYER) == "paused", "the pause")
    assert TIMER not in silomatic_timers(hass)
    await clock.advance(120)
    assert credits_events(events) == []

    await lifecycle(silo, "resumed", row)
    await wait_for(lambda: TIMER in silomatic_timers(hass), "the timer after the pause")
    await clock.advance(21)
    assert len(credits_events(events)) == 1


async def test_polling_alone_finds_the_moment(
    hass: HomeAssistant, silo: FakeSilo, live: MockConfigEntry
) -> None:
    """A jump over the start is seen with the next read of the list."""
    row = silo.add_session(media_item_id="m1", media_file_id="70", **at(100))
    await poll(hass, live)
    await settle(hass)
    events = async_capture_events(hass, "silomatic_event")

    row.update(at(START + 5))
    await poll(hass, live)

    assert len(credits_events(events)) == 1


async def test_a_title_without_a_marker(
    hass: HomeAssistant, silo: FakeSilo, live: MockConfigEntry
) -> None:
    """Neither it nor a title the profile may not see is asked for again."""
    silo.add_item("Paper Harbor", content_id="m2")
    rows = [
        silo.add_session(media_item_id=content_id, **at(10)) for content_id in ("m2", "unknown")
    ]
    await poll(hass, live)
    await settle(hass)
    for row in rows:
        row.update(at(20))
    await poll(hass, live)
    await settle(hass)

    assert TIMER not in silomatic_timers(hass)
    assert len(silo.requests_to("/catalog/items/m2")) == 1
    assert len(silo.requests_to("/catalog/items/unknown")) == 1


async def test_a_title_that_could_not_be_read_is_read_again(
    hass: HomeAssistant, silo: FakeSilo, live: MockConfigEntry, clock: Clock
) -> None:
    """A minute later, although the session brings nothing new meanwhile."""
    events = async_capture_events(hass, "silomatic_event")
    silo.fail("/catalog/items/m1", 503, times=1)
    row = silo.add_session(media_item_id="m1", media_file_id="70", **at(START - 100))
    await lifecycle(silo, "started", row)
    await wait_for(lambda: TIMER in silomatic_timers(hass), "the timer of the second read")
    assert len(silo.requests_to("/catalog/items/m1")) == 1

    await clock.advance(30)
    assert len(silo.requests_to("/catalog/items/m1")) == 1
    # The timer still needs its whole delay, see ``Clock.run_timers``.
    await clock.advance(61)
    assert len(silo.requests_to("/catalog/items/m1")) == 2

    row.update(at(START + 5))
    await poll(hass, live)
    assert len(credits_events(events)) == 1


async def test_a_title_that_cannot_be_read_is_given_up(
    hass: HomeAssistant, silo: FakeSilo, live: MockConfigEntry, clock: Clock
) -> None:
    silo.fail("/catalog/items/m1", 503)
    row = silo.add_session(media_item_id="m1", media_file_id="70", **at(START - 1000))
    await lifecycle(silo, "started", row)
    await wait_for(lambda: TIMER in silomatic_timers(hass), "the timer of the second read")

    for _ in range(4):
        await clock.advance(61)

    assert len(silo.requests_to("/catalog/items/m1")) == 3
    assert TIMER not in silomatic_timers(hass)


async def test_a_long_update_interval_does_not_delay_the_moment(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock
) -> None:
    """What an old position predicts is looked up with a read of its own."""
    silo.add_marked_item("Granite Tide", content_id="m1", credits_start=START)
    await connect(hass, silo, make_entry(silo, live_key, options={"scan_interval": 120}))
    events = async_capture_events(hass, "silomatic_event")
    row = silo.add_session(media_item_id="m1", **at(START - 90))
    await lifecycle(silo, "started", row)
    await wait_for(lambda: TIMER in silomatic_timers(hass), "the timer")

    row.update(at(START))
    await clock.advance(91)
    await clock.advance(REREAD_LIMIT)

    assert len(credits_events(events)) == 1


async def polled(hass: HomeAssistant, silo: FakeSilo, row: dict[str, Any]) -> MockConfigEntry:
    """An entry without live updates that reads the sessions every five minutes."""
    silo.add_marked_item("Granite Tide", content_id="m1", credits_start=START)
    row["media_item_id"] = "m1"
    entry = make_entry(silo, silo.add_key(), options={"scan_interval": 300})
    await setup_entry(hass, entry)
    await wait_for(lambda: TIMER in silomatic_timers(hass), "the timer")
    await settle(hass)
    assert not entry.runtime_data.realtime_connected
    return entry


async def test_steady_playback_between_two_reads_that_are_far_apart(
    hass: HomeAssistant, silo: FakeSilo, clock: Clock
) -> None:
    """One read more, at the time the credits should begin, and one event."""
    events = async_capture_events(hass, "silomatic_event")
    row = silo.add_session(**at(START - 200))
    entry = await polled(hass, silo, row)
    reads = len(session_reads(silo))

    await clock.advance(190)
    assert len(session_reads(silo)) == reads
    # The film went on meanwhile. The timer still needs its whole delay.
    row.update(at(START))
    await clock.advance(201)
    await clock.advance(REREAD_LIMIT)

    assert len(session_reads(silo)) == reads + 1
    (data,) = credits_events(events)
    assert data["credits_start"] == START
    assert data["position"] >= START

    row.update(at(START + 60))
    await poll(hass, entry)
    assert len(credits_events(events)) == 1
    assert TIMER not in silomatic_timers(hass)


async def test_a_pause_between_two_reads_that_are_far_apart(
    hass: HomeAssistant, silo: FakeSilo, clock: Clock
) -> None:
    """The credits that the last report predicts are not announced."""
    events = async_capture_events(hass, "silomatic_event")
    row = silo.add_session(**at(START - 200))
    entry = await polled(hass, silo, row)
    reads = len(session_reads(silo))

    row.update(at(START - 180), is_paused=True)
    await clock.advance(201)
    await clock.advance(REREAD_LIMIT)

    assert len(session_reads(silo)) == reads + 1
    assert state_of(hass, PLAYER) == "paused"
    assert credits_events(events) == []
    assert TIMER not in silomatic_timers(hass)

    row.update(at(START - 30), is_paused=False)
    await poll(hass, entry)
    assert credits_events(events) == []
    await clock.advance(31)
    assert len(credits_events(events)) == 1


async def test_a_player_that_reports_nothing_new_is_asked_about_once(
    hass: HomeAssistant, silo: FakeSilo, clock: Clock
) -> None:
    """No event, and no read after read until it does."""
    events = async_capture_events(hass, "silomatic_event")
    await polled(hass, silo, silo.add_session(**at(START - 200)))
    reads = len(session_reads(silo))

    await clock.advance(201)
    for _ in range(3):
        await clock.advance(REREAD_LIMIT)

    assert len(session_reads(silo)) == reads + 1
    assert credits_events(events) == []
    assert TIMER not in silomatic_timers(hass)


async def test_without_the_catalog_nothing_is_asked(hass: HomeAssistant, silo: FakeSilo) -> None:
    silo.add_marked_item("Granite Tide", content_id="m1", credits_start=START)
    silo.add_session(media_item_id="m1", **at(START - 10))

    await connect(hass, silo, make_entry(silo, silo.add_key(scopes=MONITOR_SCOPES)))

    assert not silo.requests_to("/catalog/items/*")
    assert TIMER not in silomatic_timers(hass)


async def test_unload_cancels_the_timer(
    hass: HomeAssistant, silo: FakeSilo, live: MockConfigEntry
) -> None:
    row = silo.add_session(media_item_id="m1", media_file_id="70", **at(START - 30))
    await lifecycle(silo, "started", row)
    await wait_for(lambda: TIMER in silomatic_timers(hass), "the timer")

    assert await hass.config_entries.async_unload(live.entry_id)
    await hass.async_block_till_done()

    assert silomatic_timers(hass) == []
