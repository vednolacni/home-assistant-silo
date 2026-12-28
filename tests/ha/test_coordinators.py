"""When the integration reads the server, and what a read leads to."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
import pytest

from tests.fake_silo import FakeSilo, timestamp
from tests.ha.conftest import (
    Clock,
    async_capture_events,
    connect,
    lifecycle,
    make_entry,
    poll,
    reauth_flows,
    session_reads,
    settle,
    setup_entry,
    silomatic_tasks,
    silomatic_timers,
    state_of,
    wait_for,
)

FLUSH = "silomatic library flush"
REREAD = "silomatic sessions reread"


# -------------------------------------------------------------------- sessions


async def test_connecting_reads_the_sessions_once_more(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """The subscription and the snapshot both ask for a read. One answers both."""
    await connect(hass, silo, make_entry(silo, live_key))

    assert len(session_reads(silo)) == 2
    assert REREAD not in silomatic_timers(hass)


async def test_a_frame_does_not_swallow_a_read_that_was_asked_for(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock
) -> None:
    """The list was replaced shortly after a read, and then something was paused.

    Home Assistant's own request for a refresh would be forgotten with the
    new data of the pause.
    """
    row = silo.add_session()
    # Polling rarely, so the read below is the one that was asked for.
    await connect(hass, silo, make_entry(silo, live_key, options={"scan_interval": 300}))
    silo.clear_requests()
    silo.add_session(media_title="Moved here")

    await silo.emit("sessions", "sessions.replaced")
    await wait_for(lambda: REREAD in silomatic_timers(hass), "the read timer")
    await lifecycle(silo, "paused", row)
    await wait_for(lambda: state_of(hass, "media_player.silomatic_marta") == "paused", "the pause")
    assert not session_reads(silo)

    await clock.advance(10)

    assert len(session_reads(silo)) == 1
    assert state_of(hass, "sensor.silomatic_active_streams") == "2"


async def test_time_alone_drives_the_polling(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, clock: Clock
) -> None:
    """Nobody asks for a read here but Home Assistant's timers."""
    await setup_entry(hass, make_entry(silo, admin_key))
    row = silo.add_session()
    silo.clear_requests()

    await clock.advance(11)
    assert len(session_reads(silo)) == 1
    assert state_of(hass, "media_player.silomatic_marta") == "playing"

    # The next read is planned by the one before.
    row["is_paused"] = True
    await clock.advance(11)
    assert len(session_reads(silo)) == 2
    assert state_of(hass, "media_player.silomatic_marta") == "paused"


async def test_the_interval_follows_the_socket_and_the_audience(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """While nobody watches the socket is enough, with a rare read to be sure."""
    entry = await connect(hass, silo, make_entry(silo, live_key))
    sessions = entry.runtime_data.sessions

    def seconds() -> float:
        return sessions.update_interval.total_seconds()

    assert seconds() == 60

    row = silo.add_session()
    await lifecycle(silo, "started", row)
    await wait_for(lambda: seconds() == 10, "the short interval of a playback")
    await lifecycle(silo, "stopped", row)
    await wait_for(lambda: seconds() == 60, "the long interval")

    silo.fail("/events/ws-ticket", 503)
    await silo.close_sockets(1000)
    await wait_for(lambda: seconds() == 10, "the short interval without the socket")


async def test_a_poll_without_changes_is_quiet(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Entities are asked to write their states only when a session changed."""
    row = silo.add_session()
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    calls: list[None] = []
    remove = entry.runtime_data.sessions.async_add_listener(lambda: calls.append(None))

    await poll(hass, entry)
    await poll(hass, entry)
    assert calls == []

    row["position_seconds"] = 42.0
    await poll(hass, entry)
    assert len(calls) == 1
    remove()


# --------------------------------------------------------------------- library


async def test_a_long_scan_is_not_waited_for(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock
) -> None:
    """Every frame puts the read off by 15 seconds, but not for ever."""
    entry = await connect(hass, silo, make_entry(silo, live_key))
    library = entry.runtime_data.library
    silo.clear_requests()

    async def frame() -> None:
        planned = library._flush_at
        await silo.emit("catalog", "catalog.item.changed", {"content_id": "m1", "change": "x"})
        await wait_for(lambda: library._flush_at != planned, "the frame")

    await frame()
    clock.move(60)
    await frame()
    clock.move(59)
    await frame()
    assert FLUSH in silomatic_timers(hass)
    assert not silo.requests_to("/user/libraries")

    # Two minutes after the first frame the read does not wait any longer.
    clock.move(2)
    await frame()

    await wait_for(lambda: silo.requests_to("/user/libraries"), "the read")
    await settle(hass)
    assert len(silo.requests_to("/user/libraries")) == 1


async def test_a_frame_during_a_flush_gets_its_own(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock
) -> None:
    """What changed after the lists were read is not in them."""
    silo.add_library("Movies", library_id="1")
    await connect(hass, silo, make_entry(silo, live_key))
    events = async_capture_events(hass, "silomatic_event")
    silo.clear_requests()

    async def added(content_id: str) -> None:
        silo.add_item(content_id, content_id=content_id, library="1", added_at=timestamp())
        await silo.emit(
            "catalog", "catalog.item.changed", {"content_id": content_id, "change": "added"}
        )
        await wait_for(lambda: FLUSH in silomatic_timers(hass), "the flush timer")

    await added("m1")
    silo.stall("/user/libraries")
    clock.run_timers(15)
    await silo.wait_until(lambda: bool(silo.requests_to("/user/libraries")), what="the flush")
    assert FLUSH not in silomatic_timers(hass)
    await added("m2")
    assert "silomatic library refresh" in silomatic_tasks()

    silo.release()
    await settle(hass)
    assert len(silo.requests_to("/user/libraries")) == 1
    assert FLUSH in silomatic_timers(hass)
    await clock.advance(15)

    assert len(silo.requests_to("/user/libraries")) == 2
    assert sorted(event.data["content_id"] for event in events) == ["m1", "m2"]


async def test_an_unmatched_file_is_held_back(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock
) -> None:
    """A file gets its title and its final id soon, or else is announced as it is."""
    silo.add_library("Movies", library_id="1")
    await connect(hass, silo, make_entry(silo, live_key))
    events = async_capture_events(hass, "silomatic_event")
    silo.add_item("paper.harbor", content_id="local-1", library="1", added_at=timestamp())
    await silo.emit("catalog", "catalog.item.changed", {"content_id": "local-1", "change": "added"})
    await wait_for(lambda: FLUSH in silomatic_timers(hass), "the flush timer")

    await clock.advance(15)
    assert events == []
    assert FLUSH in silomatic_timers(hass)

    await clock.advance(600)
    assert [event.data["content_id"] for event in events] == ["local-1"]


async def test_news_found_by_polling_is_announced_at_once(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """An administrator key opens no socket, so the lists are all there is."""
    silo.add_item("Already here", content_id="m1", added_at=timestamp())
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    events = async_capture_events(hass, "silomatic_event")
    silo.add_item("Paper Harbor", content_id="m2", added_at=timestamp())

    await poll(hass, entry, "library")

    await wait_for(lambda: events, "the event")
    await settle(hass)
    assert [(event.data["type"], event.data["content_id"]) for event in events] == [
        ("library_item_added", "m2")
    ]


async def test_a_new_connection_reads_everything_again(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock
) -> None:
    """Nothing is replayed, so what was missed has to be read."""
    entry = await connect(hass, silo, make_entry(silo, live_key))
    silo.clear_requests()

    await silo.close_sockets(1000)

    await wait_for(lambda: silo.requests_to("/user/libraries"), "the read of the library")
    assert entry.runtime_data.realtime_connected
    # The sessions were read a moment ago, so this one waits for its turn.
    await clock.advance(10)
    assert session_reads(silo)


# --------------------------------------------------------------- rejected keys


@pytest.mark.parametrize(
    ("name", "path"),
    [
        ("sessions", "/admin/sessions"),
        ("server", "/admin/server/status"),
        ("library", "/user/libraries"),
    ],
)
async def test_a_key_rejected_during_a_read_asks_for_a_new_one(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, name: str, path: str
) -> None:
    """Each coordinator notices by itself."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    silo.fail(path, 401)

    await poll(hass, entry, name)

    (flow,) = reauth_flows(hass)
    assert flow["context"]["entry_id"] == entry.entry_id


async def test_a_key_rejected_while_reading_the_history(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The second request of a poll counts like the first."""
    row = silo.add_session()
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    silo.end_session(row["session_id"])
    silo.fail("/admin/playback-history/*", 401)

    await poll(hass, entry)

    assert len(reauth_flows(hass)) == 1


async def test_a_key_rejected_while_reading_the_directory(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, clock: Clock
) -> None:
    """The accounts are read every half hour, after the status."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    silo.fail("/admin/users", 401)
    await poll(hass, entry, "server")
    assert not reauth_flows(hass)

    clock.move(1801)
    await poll(hass, entry, "server")

    assert len(reauth_flows(hass)) == 1


# ------------------------------------------------------------------- directory


async def test_a_disabled_account(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """Its profiles get their players once it is enabled, without a reload."""
    viewer: dict[str, Any] = silo.add_user("ines", profiles=("Ines",))
    viewer["enabled"] = False
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    server = entry.runtime_data.server
    calls: list[None] = []
    remove = server.async_add_directory_listener(lambda: calls.append(None))
    assert hass.states.get("media_player.silomatic_ines") is None

    await server.async_refresh_directory()
    assert calls == []

    viewer["enabled"] = True
    await server.async_refresh_directory()
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert state_of(hass, "media_player.silomatic_ines") == "idle"

    viewer["enabled"] = False
    await server.async_refresh_directory()
    assert len(calls) == 2
    remove()
