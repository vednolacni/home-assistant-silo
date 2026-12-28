"""The events socket client against the fake server. Nothing here really waits."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
import contextlib
import itertools
from typing import Any

import pytest

from custom_components.silomatic import realtime
from custom_components.silomatic.api import SiloClient
from custom_components.silomatic.realtime import (
    AUTHORITY_WAIT,
    BACKOFF_MAX,
    BACKOFF_MIN,
    RETRY_AFTER_CAP,
    STABLE_SECONDS,
    RealtimeStop,
    SiloRealtime,
    backoff_delay,
)
from tests.fake_silo import (
    CLOSE_ACCESS_CHANGED,
    CLOSE_AUTHORITY_UNAVAILABLE,
    CLOSE_CREDENTIAL_INVALID,
    CLOSE_LIFETIME_ENDED,
    EVENTS_PROTOCOL,
    FakeSilo,
)

TICKET = "/events/ws-ticket"


class Listener:
    """Run a socket client and record everything it does.

    ``now`` is its clock. A wait is recorded and ends at once until ``patience``
    waits were made; the next one never ends, so a loop comes to rest.
    """

    def __init__(
        self, client: SiloClient, channels: tuple[str, ...] = ("sessions", "catalog")
    ) -> None:
        self.now = 1000.0
        self.patience = 1000
        self.waits: list[float] = []
        self.frames: list[dict[str, Any]] = []
        self.states: list[tuple[bool, frozenset[str]]] = []
        self.stops: list[RealtimeStop] = []
        self.access_changes = 0
        self.changed = asyncio.Event()
        self.realtime = SiloRealtime(
            client,
            channels,
            on_frame=self._frame,
            on_state=self._state,
            on_stopped=self._stop,
            on_access_changed=self._access,
            sleep=self._sleep,
            clock=lambda: self.now,
        )
        self.task: asyncio.Task[None] | None = None

    def _frame(self, frame: dict[str, Any]) -> None:
        self.frames.append(frame)
        self.changed.set()

    def _state(self, connected: bool, channels: frozenset[str]) -> None:
        self.states.append((connected, channels))
        self.changed.set()

    def _stop(self, reason: RealtimeStop) -> None:
        self.stops.append(reason)

    def _access(self) -> None:
        self.access_changes += 1

    async def _sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.changed.set()
        if len(self.waits) > self.patience:
            await asyncio.Event().wait()

    def start(self) -> asyncio.Task[None]:
        self.task = asyncio.create_task(self.realtime.run())
        return self.task

    async def until(self, condition: Callable[[], bool]) -> None:
        async with asyncio.timeout(5):
            while not condition():
                self.changed.clear()
                await self.changed.wait()

    async def finished(self) -> None:
        assert self.task is not None
        async with asyncio.timeout(5):
            await self.task


@pytest.fixture
def full_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Take the chance out of the backoff: nothing is taken off a wait."""
    monkeypatch.setattr(realtime.random, "random", lambda: 0.0)


@pytest.fixture
async def listener(monitor_client: SiloClient) -> AsyncIterator[Listener]:
    """A listener of a monitoring key, stopped at the end of the test."""
    made = Listener(monitor_client)
    yield made
    if made.task is not None:
        made.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await made.task


async def test_life_of_a_socket(silo: FakeSilo, listener: Listener) -> None:
    listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: bool(listener.frames))
    assert socket.offered == (EVENTS_PROTOCOL, f"silo.ticket.{socket.ticket}")
    assert socket.declared == ("sessions", "catalog")
    assert socket.ticket not in silo.requests[-1].path
    assert listener.realtime.connected
    assert listener.realtime.channels == {"sessions", "catalog"}
    assert listener.states == [(True, frozenset({"sessions", "catalog"}))]
    assert listener.frames[0]["type"] == "snapshot"

    sent = await silo.emit("sessions", "session.stopped", {"session_id": "a"})
    await listener.until(lambda: len(listener.frames) == 2)
    assert listener.frames[1] == sent
    assert listener.waits == []


async def test_subscribe_frame_is_sent_when_asked_for(silo: FakeSilo, listener: Listener) -> None:
    silo.subscribe_frame_required = True
    listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: listener.realtime.connected)
    assert socket.received == [{"type": "subscribe", "channels": ["sessions", "catalog"]}]


async def test_only_offered_channels_are_subscribed(
    silo: FakeSilo, make_client: Callable[..., SiloClient], user_key: str
) -> None:
    silo.subscribe_frame_required = True
    listener = Listener(make_client(user_key))
    task = listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: listener.realtime.connected)
    assert socket.received == [{"type": "subscribe", "channels": ["catalog"]}]
    assert listener.realtime.channels == {"catalog"}
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_a_frame_proves_its_subscription(silo: FakeSilo, listener: Listener) -> None:
    listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: listener.realtime.connected)
    await socket.send({"type": "event", "channel": "downloads", "event": "x", "data": {}})
    await listener.until(lambda: "downloads" in listener.realtime.channels)


async def test_noise_and_failing_handler_do_not_end_the_socket(
    silo: FakeSilo, listener: Listener
) -> None:
    listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: bool(listener.frames))
    seen = listener.realtime._on_frame

    def fail(frame: dict[str, Any]) -> None:
        seen(frame)
        raise RuntimeError("handler")

    listener.realtime._on_frame = fail
    for noise in ("not json", "[1]", b"\x00", {"type": "error"}, {"type": "future"}):
        await socket.send(noise)
    await silo.emit("sessions", "session.paused", {})
    await silo.emit("sessions", "session.resumed", {})
    await listener.until(lambda: len(listener.frames) == 3)
    assert not socket.closed
    assert listener.waits == []


def test_backoff_delay_takes_off_at_most_half(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(realtime.random, "random", lambda: 0.0)
    assert backoff_delay(8) == 8
    monkeypatch.setattr(realtime.random, "random", lambda: 1.0)
    assert backoff_delay(8) == 4


async def test_backoff_grows_to_its_bound(
    silo: FakeSilo, listener: Listener, full_wait: None
) -> None:
    silo.drop(TICKET)
    listener.patience = 7
    listener.start()
    await listener.until(lambda: len(listener.waits) == 7)
    assert listener.waits == [1, 2, 4, 8, 16, BACKOFF_MAX, BACKOFF_MAX]
    assert listener.states == []


async def test_greeting_resets_the_backoff(
    silo: FakeSilo, listener: Listener, full_wait: None
) -> None:
    silo.drop(TICKET, times=3)
    listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: listener.realtime.connected)
    assert listener.waits == [1, 2, 4]
    await socket.drop()
    await silo.wait_for_socket(2)
    assert listener.waits == [1, 2, 4, BACKOFF_MIN]
    assert listener.states[1] == (False, frozenset())


@pytest.mark.parametrize("lived", [STABLE_SECONDS, STABLE_SECONDS - 1])
async def test_ended_lifetime_reconnects_at_once_when_stable(
    silo: FakeSilo, listener: Listener, full_wait: None, lived: float
) -> None:
    listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: listener.realtime.connected)
    listener.now += lived
    await socket.close(CLOSE_LIFETIME_ENDED, "lifetime_ended")
    second = await silo.wait_for_socket(2)
    assert listener.waits == ([] if lived >= STABLE_SECONDS else [BACKOFF_MIN])
    assert second.ticket != socket.ticket
    assert listener.access_changes == 0


async def test_unavailable_authority_waits_its_own_time(silo: FakeSilo, listener: Listener) -> None:
    listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: listener.realtime.connected)
    await socket.close(CLOSE_AUTHORITY_UNAVAILABLE, "authority_unavailable")
    await silo.wait_for_socket(2)
    assert listener.waits == [AUTHORITY_WAIT]


async def test_invalid_credential_ends_the_loop(silo: FakeSilo, listener: Listener) -> None:
    listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: listener.realtime.connected)
    await socket.close(CLOSE_CREDENTIAL_INVALID, "credential_invalid")
    await listener.finished()
    assert listener.stops == [RealtimeStop.CREDENTIAL]
    assert listener.realtime.stopped is RealtimeStop.CREDENTIAL
    assert listener.states[-1] == (False, frozenset())
    assert len(silo.sockets) == 1


async def test_access_changed_is_reported_and_the_loop_goes_on(
    silo: FakeSilo, listener: Listener
) -> None:
    listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: listener.realtime.connected)
    listener.now += 60
    await socket.access_changed()
    await silo.wait_for_socket(2)
    await listener.until(lambda: listener.realtime.connected)
    assert listener.access_changes == 1
    assert listener.waits == []
    assert listener.stops == []


async def test_close_code_alone_reports_changed_access(silo: FakeSilo, listener: Listener) -> None:
    listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: listener.realtime.connected)
    listener.now += 60
    await socket.close(CLOSE_ACCESS_CHANGED, "access_changed")
    await silo.wait_for_socket(2)
    assert listener.access_changes == 1


async def test_failing_access_handler_does_not_end_the_loop(
    silo: FakeSilo, listener: Listener
) -> None:
    def fail() -> None:
        raise RuntimeError("handler")

    listener.realtime._on_access_changed = fail
    listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: listener.realtime.connected)
    await socket.access_changed()
    await silo.wait_for_socket(2)


@pytest.mark.parametrize(
    ("status", "reason"), [(401, RealtimeStop.CREDENTIAL), (403, RealtimeStop.FORBIDDEN)]
)
async def test_refused_ticket_ends_the_loop(
    silo: FakeSilo, listener: Listener, status: int, reason: RealtimeStop
) -> None:
    silo.fail(TICKET, status)
    listener.start()
    await listener.finished()
    assert listener.stops == [reason]
    assert listener.waits == []
    assert len(silo.requests_to(TICKET)) == 1


async def test_no_wanted_channel_has_its_own_reason(
    silo: FakeSilo, make_client: Callable[..., SiloClient], user_key: str
) -> None:
    listener = Listener(make_client(user_key), ("sessions",))
    listener.start()
    await listener.finished()
    assert listener.stops == [RealtimeStop.NO_CHANNELS]
    assert not listener.realtime.connected
    assert listener.access_changes == 0


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize(
    ("retry_after", "waits"),
    [(30, [30, 30]), (600, [RETRY_AFTER_CAP, RETRY_AFTER_CAP]), (None, [1, 2])],
)
async def test_retry_after_of_a_refused_ticket(
    silo: FakeSilo,
    listener: Listener,
    full_wait: None,
    status: int,
    retry_after: int | None,
    waits: list[float],
) -> None:
    headers = {} if retry_after is None else {"Retry-After": str(retry_after)}
    silo.fail(TICKET, status, headers=headers)
    listener.patience = 2
    listener.start()
    await listener.until(lambda: len(listener.waits) == 2)
    assert listener.waits == waits


async def test_retry_after_does_not_shorten_the_backoff(
    silo: FakeSilo, listener: Listener, full_wait: None
) -> None:
    silo.fail(TICKET, 503, headers={"Retry-After": "2"})
    listener.patience = 4
    listener.start()
    await listener.until(lambda: len(listener.waits) == 4)
    assert listener.waits == [2, 2, 4, 8]


@pytest.mark.parametrize("body", [{}, {"ticket": ""}, {"ticket": 5}])
async def test_answer_without_a_ticket_is_retried(
    silo: FakeSilo, listener: Listener, full_wait: None, body: dict[str, Any]
) -> None:
    silo.respond(TICKET, body, times=1)
    listener.start()
    await silo.wait_for_socket()
    assert listener.waits == [BACKOFF_MIN]


@pytest.mark.parametrize("selected", [None, "silo.ticket.{ticket}"])
async def test_wrong_subprotocol_is_not_used(
    silo: FakeSilo, listener: Listener, full_wait: None, selected: str | None
) -> None:
    silo.socket_protocol = selected
    listener.patience = 2
    listener.start()
    await listener.until(lambda: len(listener.waits) == 2)
    assert listener.waits == [1, 2]
    assert listener.states == []
    assert listener.frames == []


async def test_cancelling_closes_the_socket_silently(silo: FakeSilo, listener: Listener) -> None:
    task = listener.start()
    socket = await silo.wait_for_socket()
    await listener.until(lambda: listener.realtime.connected)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await socket.wait_closed()
    assert not listener.realtime.connected
    assert listener.realtime.channels == frozenset()
    assert listener.states == [(True, frozenset({"sessions", "catalog"}))]
    assert listener.stops == []


async def test_works_without_the_optional_handlers(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    ticks = itertools.count(0, 100)
    client = SiloRealtime(
        monitor_client,
        ["sessions"],
        on_frame=lambda frame: None,
        on_state=lambda connected, channels: None,
        clock=lambda: float(next(ticks)),
    )
    task = asyncio.create_task(client.run())
    await (await silo.wait_for_socket()).access_changed()
    await (await silo.wait_for_socket(2)).close(CLOSE_CREDENTIAL_INVALID)
    async with asyncio.timeout(5):
        await task
    assert client.stopped is RealtimeStop.CREDENTIAL
