"""Events: on the Home Assistant bus and in the event entities."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
import pytest

from tests.fake_silo import FakeSilo, timestamp
from tests.ha.conftest import (
    Clock,
    MockConfigEntry,
    async_capture_events,
    attributes,
    connect,
    lifecycle,
    make_entry,
    poll,
    setup_entry,
    silomatic_timers,
    state_of,
    wait_for,
)

PLAYBACK = "event.silomatic_playback"
LIBRARY = "event.silomatic_library"


def types(events: list[Any]) -> list[str]:
    """Types of the captured events, oldest first."""
    return [event.data["type"] for event in events]


async def catalog_changed(
    hass: HomeAssistant, silo: FakeSilo, content_id: str, change: str
) -> None:
    """Announce a catalog change and wait until its flush is planned."""
    await silo.emit("catalog", "catalog.item.changed", {"content_id": content_id, "change": change})
    await wait_for(lambda: "silomatic library flush" in silomatic_timers(hass), "the flush timer")


@pytest.fixture
async def live(hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock) -> MockConfigEntry:
    """An entry with live updates and a movie library, with the clock in hand."""
    silo.add_library("Movies", library_id="lib-movies")
    return await connect(hass, silo, make_entry(silo, live_key))


# --------------------------------------------------------------------- playback


async def test_playback_events_from_the_socket(
    hass: HomeAssistant, silo: FakeSilo, live: MockConfigEntry
) -> None:
    """Each transition is one event, on the bus and in the entity."""
    events = async_capture_events(hass, "silomatic_event")
    assert state_of(hass, PLAYBACK) == "unknown"
    row = silo.add_session(
        media_type="movie", media_item_id="m1", client_name="Silo TV", device_id="tv-1"
    )

    for number, (name, expected) in enumerate(
        (
            ("started", "playback_started"),
            ("paused", "playback_paused"),
            ("resumed", "playback_resumed"),
            ("stopped", "playback_stopped"),
        ),
        start=1,
    ):
        extra = {"end_reason": "expired"} if name == "stopped" else {}
        await lifecycle(silo, name, row, **extra)
        await wait_for(lambda number=number: len(events) >= number, expected)
        assert attributes(hass, PLAYBACK)["event_type"] == expected

    assert types(events) == [
        "playback_started",
        "playback_paused",
        "playback_resumed",
        "playback_stopped",
    ]
    started, stopped = events[0].data, events[-1].data
    assert started["config_entry_id"] == live.entry_id
    assert started["session_id"] == row["session_id"]
    assert started["profile_name"] == "Marta"
    assert started["media_type"] == "movie"
    assert started["content_id"] == "m1"
    assert started["title"] == "Granite Tide"
    assert "end_reason" not in started
    assert stopped["end_reason"] == "expired"
    shown = attributes(hass, PLAYBACK)
    assert shown["end_reason"] == "expired"
    assert shown["media_type"] == "movie"
    # What the server did not say has no attribute.
    assert "series_title" not in shown
    # Every user of Home Assistant can read a state. The profile says who it was.
    assert shown["profile_name"] == "Marta"
    for name in ("device_id", "profile_id", "session_id", "user_id", "username"):
        assert started[name]
        assert name not in shown


async def test_playback_events_from_polling(hass: HomeAssistant, silo: FakeSilo) -> None:
    """What plays when the integration starts did not start then."""
    first = silo.add_session(media_title="Already on")
    entry = await setup_entry(hass, make_entry(silo, silo.add_key()))
    events = async_capture_events(hass, "silomatic_event")
    await poll(hass, entry)
    assert events == []

    second = silo.add_session(media_title="New")
    first["is_paused"] = True
    await poll(hass, entry)
    silo.end_session(second["session_id"])
    silo.add_history(second, end_reason="terminated")
    await poll(hass, entry)

    assert sorted(types(events)) == ["playback_paused", "playback_started", "playback_stopped"]
    stopped = events[-1].data
    assert stopped["media_title"] == "New"
    assert stopped["end_reason"] == "terminated"


# ---------------------------------------------------------------------- library


async def test_a_new_movie(
    hass: HomeAssistant, silo: FakeSilo, live: MockConfigEntry, clock: Clock
) -> None:
    """The type of the event and the kind of the item do not get in each other's way."""
    events = async_capture_events(hass, "silomatic_event")
    silo.add_item(
        "Paper Harbor",
        content_id="m1",
        library="lib-movies",
        added_at=timestamp(),
        year=2026,
        overview="A lighthouse keeper writes letters.",
    )

    await catalog_changed(hass, silo, "m1", "added")
    assert events == []
    await clock.advance(15)

    (event,) = events
    assert event.data["type"] == "library_item_added"
    assert event.data["media_type"] == "movie"
    assert event.data["config_entry_id"] == live.entry_id
    assert event.data["content_id"] == "m1"
    assert event.data["title"] == "Paper Harbor"
    shown = attributes(hass, LIBRARY)
    assert shown["event_type"] == "library_item_added"
    assert shown["media_type"] == "movie"
    assert shown["overview"] == "A lighthouse keeper writes letters."
    assert state_of(hass, PLAYBACK) == "unknown"
    # The flush read the lists again, so the sensors know the movie too.
    assert state_of(hass, "sensor.silomatic_movies") == "1"
    assert state_of(hass, "sensor.silomatic_latest_movie") == "Paper Harbor"


async def test_many_new_movies_are_one_event(
    hass: HomeAssistant, silo: FakeSilo, live: MockConfigEntry, clock: Clock
) -> None:
    """The first scan of a library must not send hundreds of notifications."""
    events = async_capture_events(hass, "silomatic_event")
    for number in range(11):
        silo.add_item(
            f"Movie {number}", content_id=f"m{number}", library="lib-movies", added_at=timestamp()
        )
        await catalog_changed(hass, silo, f"m{number}", "added")
    # The frames travel one after another; the last one has to have arrived.
    await wait_for(lambda: len(live.runtime_data.library._news._arrivals) == 11, "every frame")

    await clock.advance(15)

    (event,) = events
    assert event.data["type"] == "library_items_added"
    assert event.data["count"] == 11
    assert set(event.data["content_ids"]) == {f"m{number}" for number in range(11)}
    assert attributes(hass, LIBRARY)["count"] == 11


async def test_a_removed_movie_is_announced_after_ten_minutes(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock
) -> None:
    """An item that comes back soon was never gone, so the news waits, by itself."""
    silo.add_library("Movies", library_id="lib-movies")
    silo.add_item("Paper Harbor", content_id="m1", library="lib-movies")
    await connect(hass, silo, make_entry(silo, live_key))
    events = async_capture_events(hass, "silomatic_event")
    del silo.items["m1"]

    await catalog_changed(hass, silo, "m1", "removed")
    await clock.advance(15)
    assert events == []
    assert state_of(hass, "sensor.silomatic_movies") == "0"

    # No frame comes any more.
    await clock.advance(600)

    (event,) = events
    assert event.data["type"] == "library_item_removed"
    assert event.data["content_id"] == "m1"
    assert attributes(hass, LIBRARY)["event_type"] == "library_item_removed"


async def test_an_old_movie_in_a_second_library_is_no_news(
    hass: HomeAssistant, silo: FakeSilo, live: MockConfigEntry, clock: Clock
) -> None:
    """The server calls that "added" as well."""
    events = async_capture_events(hass, "silomatic_event")
    silo.add_item(
        "Old Harbor", content_id="m1", library="lib-movies", added_at="2020-01-01T00:00:00.000Z"
    )

    await catalog_changed(hass, silo, "m1", "added")
    await clock.advance(15)

    assert silo.requests_to("/admin/catalog/items")
    assert events == []


# ------------------------------------------------------------------------- bus


async def test_one_failing_listener_does_not_stop_the_others(
    hass: HomeAssistant,
    silo: FakeSilo,
    live: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The events of a session must reach every entity that listens."""
    bus = live.runtime_data.events
    heard: list[str] = []

    def broken(event_type: str, data: dict[str, Any]) -> None:
        raise RuntimeError("a listener with a bug")

    remove_broken = bus.async_listen(broken)
    remove = bus.async_listen(lambda event_type, data: heard.append(event_type))
    events = async_capture_events(hass, "silomatic_event")

    await lifecycle(silo, "started", silo.add_session())
    await wait_for(lambda: heard, "the listener after the broken one")

    assert heard == ["playback_started"]
    assert types(events) == ["playback_started"]
    assert attributes(hass, PLAYBACK)["event_type"] == "playback_started"
    assert "Unexpected error in a listener for Silo events" in caplog.text
    remove_broken()
    remove()


async def test_the_data_cannot_rename_an_event(
    hass: HomeAssistant, silo: FakeSilo, live: MockConfigEntry
) -> None:
    """``type`` is always the event type, whatever a payload brings along."""
    events = async_capture_events(hass, "silomatic_event")

    live.runtime_data.events.async_emit("library_item_added", {"type": "movie", "title": "X"})
    await hass.async_block_till_done()

    assert types(events) == ["library_item_added"]
    assert events[0].data["title"] == "X"
