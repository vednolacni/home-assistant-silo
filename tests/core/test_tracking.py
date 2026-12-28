"""Rules that decide what happened to the live sessions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from custom_components.silomatic.api import (
    SiloAuthError,
    SiloClient,
    SiloConnectionError,
    SiloNotFoundError,
    SiloUnavailableError,
)
from custom_components.silomatic.const import (
    EVENT_PLAYBACK_PAUSED,
    EVENT_PLAYBACK_RESUMED,
    EVENT_PLAYBACK_STARTED,
    EVENT_PLAYBACK_STOPPED,
    MISSING_GRACE,
)
from custom_components.silomatic.tracking import (
    HISTORY_WAIT,
    MAX_ENDED,
    MAX_HISTORY_READS,
    REREAD_COOLDOWN,
    REREAD_SETTLE,
    FrameOutcome,
    RereadGate,
    SessionTracker,
    SessionUpdate,
)
from tests.fake_silo import FakeSilo

STARTED = (EVENT_PLAYBACK_STARTED, None)
PAUSED = (EVENT_PLAYBACK_PAUSED, None)
RESUMED = (EVENT_PLAYBACK_RESUMED, None)
STOPPED = (EVENT_PLAYBACK_STOPPED, None)


def row(session_id: str = "a", **fields: Any) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "user_id": "1",
        "profile_id": "p",
        "media_file_id": "70",
        "is_paused": False,
        **fields,
    }


def event(name: str, session_id: str = "a", **data: Any) -> dict[str, Any]:
    return {
        "type": "event",
        "channel": "sessions",
        "event": f"session.{name}",
        "data": {"session_id": session_id, **data},
    }


def told(update: SessionUpdate | None) -> list[tuple[str, str | None]]:
    assert update is not None
    return [(item.event_type, item.end_reason) for item in update.events]


class Bench:
    """A tracker with a clock and a playback history a test controls."""

    def __init__(self) -> None:
        self.tracker = SessionTracker()
        self.now = 1000.0
        self.history: dict[str, Any] = {}
        self.reads: list[str] = []
        self.during_read: list[Any] = []

    async def read_history(self, session_id: str) -> Mapping[str, Any]:
        self.reads.append(session_id)
        for action in self.during_read:
            action()
        answer = self.history.get(session_id)
        if answer is None:
            raise SiloNotFoundError(404)
        if isinstance(answer, Exception):
            raise answer
        return {"session_id": session_id, "end_reason": answer or None}

    async def poll(self, *rows: Mapping[str, Any], after: float = 0) -> SessionUpdate:
        self.now += after
        return await self.tracker.reconcile(rows, self.read_history, lambda: self.now)

    def frame(self, frame: Mapping[str, Any], after: float = 0) -> FrameOutcome:
        self.now += after
        return self.tracker.handle_frame(frame, self.now)

    @property
    def paused(self) -> bool:
        return self.tracker.sessions["a"].is_paused


@pytest.fixture
def bench() -> Bench:
    return Bench()


@pytest.fixture
async def playing(bench: Bench) -> Bench:
    """Session ``a`` was playing when the integration started."""
    await bench.poll(row(lifecycle_seq=5))
    return bench


# ---------------------------------------------------------------- list reads


async def test_first_list_announces_nothing(bench: Bench) -> None:
    update = await bench.poll(row())
    assert list(update.sessions) == ["a"]
    assert told(update) == []


async def test_list_changes_are_announced(playing: Bench) -> None:
    assert told(await playing.poll(row(lifecycle_seq=5), row("b"))) == [STARTED]
    assert told(await playing.poll(row(lifecycle_seq=6, is_paused=True), row("b"))) == [PAUSED]
    assert told(await playing.poll(row(lifecycle_seq=7), row("b"))) == [RESUMED]
    assert told(await playing.poll(row(lifecycle_seq=7), row("b"))) == []


async def test_row_without_an_id_is_ignored(bench: Bench) -> None:
    assert (await bench.poll(row(""))).sessions == {}


async def test_other_file_is_no_new_playback(playing: Bench) -> None:
    update = await playing.poll(row(lifecycle_seq=5, media_file_id="71"))
    assert told(update) == []
    assert update.sessions["a"].media_file_id == "71"
    changed = row(lifecycle_seq=6, media_file_id="72", is_paused=True)
    assert told(await playing.poll(changed)) == [PAUSED]


# -------------------------------------------------------------------- frames


@pytest.mark.parametrize(
    "frame",
    [
        {"type": "snapshot", "channel": "sessions", "data": None},
        {"type": "event", "channel": "sessions", "event": "sessions.replaced", "data": None},
        {"type": "event", "event": "session.paused", "data": {}},
        event("moved"),
        event("paused", "unknown", state="paused", seq=9),
    ],
)
async def test_frame_that_says_too_little_asks_for_a_read(
    playing: Bench, frame: dict[str, Any]
) -> None:
    assert playing.frame(frame) == FrameOutcome(reread=True)


async def test_events_are_applied_at_once(playing: Bench) -> None:
    started = playing.frame(event("started", "b", seq=8, state="playing", session=row("b")))
    assert told(started.update) == [STARTED]
    assert playing.tracker.sessions["b"].lifecycle_seq == 8
    paused = playing.frame(event("paused", seq=9, state="paused", session=row(is_paused=True)))
    assert told(paused.update) == [PAUSED]
    # Without a row the state decides.
    assert told(playing.frame(event("resumed", seq=10, state="playing")).update) == [RESUMED]
    stopped = playing.frame(event("stopped", seq=11, end_reason="expired"))
    assert told(stopped.update) == [(EVENT_PLAYBACK_STOPPED, "expired")]
    assert stopped.update is not None
    assert stopped.update.ended == ["a"]
    assert list(playing.tracker.sessions) == ["b"]


async def test_older_event_is_ignored(playing: Bench) -> None:
    playing.frame(event("paused", seq=9, state="paused"))
    assert playing.frame(event("resumed", seq=8, state="playing")) == FrameOutcome()
    assert playing.paused


async def test_stopped_without_a_reason(playing: Bench) -> None:
    assert told(playing.frame(event("stopped", end_reason=None)).update) == [STOPPED]


async def test_ended_session_does_not_come_back(playing: Bench) -> None:
    playing.frame(event("stopped", seq=6))
    assert (await playing.poll(row(lifecycle_seq=5))).sessions == {}
    assert playing.frame(event("resumed", seq=7, session=row())) == FrameOutcome()
    # Also when the end was heard of first.
    assert playing.frame(event("stopped", "b", seq=8)) == FrameOutcome()
    assert (await playing.poll(row("b"))).sessions == {}


async def test_memory_of_ended_sessions_is_bounded(bench: Bench) -> None:
    for number in range(MAX_ENDED + 1):
        bench.frame(event("stopped", f"s{number}"))
    assert list((await bench.poll(row("s0"), row("s1"))).sessions) == ["s0"]


# ----------------------------------------------------------- event beats row


async def test_row_with_an_older_sequence_keeps_the_event_state(playing: Bench) -> None:
    playing.frame(event("paused", seq=9, state="paused"))
    update = await playing.poll(row(lifecycle_seq=5, position_seconds=12), after=MISSING_GRACE * 10)
    assert told(update) == []
    assert playing.paused
    assert playing.tracker.sessions["a"].position == 12
    assert told(await playing.poll(row(lifecycle_seq=10))) == [RESUMED]


async def test_row_without_a_sequence_is_trusted_after_a_while(playing: Bench) -> None:
    playing.frame(event("paused", seq=9, state="paused"))
    assert told(await playing.poll(row(), after=MISSING_GRACE - 1)) == []
    assert playing.paused
    assert told(await playing.poll(row(), after=1)) == [RESUMED]


# --------------------------------------------------------- missing from the list


async def test_fresh_session_is_kept_without_asking(playing: Bench) -> None:
    playing.frame(event("started", "b", seq=8, session=row("b")))
    update = await playing.poll(row(lifecycle_seq=5), after=MISSING_GRACE - 1)
    assert set(update.sessions) == {"a", "b"}
    assert playing.reads == []


async def test_history_entry_ends_a_missing_session_at_once(playing: Bench) -> None:
    playing.history["a"] = "stopped"
    update = await playing.poll()
    assert told(update) == [(EVENT_PLAYBACK_STOPPED, "stopped")]
    assert update.ended == ["a"]
    # Final: neither a stale list nor a late event brings it up again.
    assert (await playing.poll(row())).sessions == {}
    assert playing.frame(event("stopped", end_reason="stopped")) == FrameOutcome()


@pytest.mark.parametrize("answer", [None, "", SiloUnavailableError(503), SiloConnectionError("x")])
async def test_missing_session_without_an_end_is_kept(playing: Bench, answer: Any) -> None:
    playing.history["a"] = answer
    for _ in range(3):
        update = await playing.poll(after=10)
        assert list(update.sessions) == ["a"]
        assert told(update) == []
    # It was moving between servers.
    assert told(await playing.poll(row(lifecycle_seq=5), after=10)) == []


async def test_missing_session_ends_without_a_reason_after_the_bound(playing: Bench) -> None:
    await playing.poll()
    assert told(await playing.poll(after=HISTORY_WAIT - 1)) == []
    assert told(await playing.poll(after=1)) == [STOPPED]
    # Nobody said it ended, so it may start again.
    assert told(await playing.poll(row())) == [STARTED]


async def test_return_starts_the_bound_again(playing: Bench) -> None:
    await playing.poll()
    await playing.poll(row(lifecycle_seq=5), after=HISTORY_WAIT - 1)
    assert told(await playing.poll(after=1)) == []
    playing.frame(event("paused", seq=9, state="paused"), after=HISTORY_WAIT - 1)
    assert told(await playing.poll(after=1)) == []


async def test_stop_during_the_check_reports_its_reason_once(playing: Bench) -> None:
    await playing.poll()
    outcome = playing.frame(event("stopped", seq=9, end_reason="terminated"), after=5)
    assert told(outcome.update) == [(EVENT_PLAYBACK_STOPPED, "terminated")]
    playing.history["a"] = "terminated"
    assert told(await playing.poll(after=5)) == []


async def test_stop_while_the_history_is_being_read(playing: Bench) -> None:
    heard: list[tuple[str, str | None]] = []
    playing.during_read.append(
        lambda: heard.extend(told(playing.frame(event("stopped", end_reason="expired")).update))
    )
    playing.history["a"] = "expired"
    update = await playing.poll()
    assert heard == [(EVENT_PLAYBACK_STOPPED, "expired")]
    assert told(update) == []
    assert update.sessions == {}


async def test_start_while_the_history_is_being_read(playing: Bench) -> None:
    playing.during_read.append(
        lambda: playing.frame(event("started", "b", seq=8, session=row("b")))
    )
    playing.history["a"] = "stopped"
    update = await playing.poll()
    assert list(update.sessions) == ["b"]
    assert told(update) == [(EVENT_PLAYBACK_STOPPED, "stopped")]


async def test_rejected_key_is_raised(playing: Bench) -> None:
    playing.history["a"] = SiloAuthError(401)
    with pytest.raises(SiloAuthError):
        await playing.poll()
    assert list(playing.tracker.sessions) == ["a"]


async def test_history_reads_are_bounded_and_take_turns(bench: Bench) -> None:
    names = [f"s{number:02d}" for number in range(MAX_HISTORY_READS + 3)]
    await bench.poll(*(row(name) for name in names))
    await bench.poll(after=1)
    assert bench.reads == names[:MAX_HISTORY_READS]
    bench.reads.clear()
    await bench.poll(after=1)
    assert bench.reads[:3] == names[MAX_HISTORY_READS:]
    assert len(bench.reads) == MAX_HISTORY_READS


async def test_failing_history_is_asked_once_per_pass(bench: Bench) -> None:
    await bench.poll(row("a"), row("b"))
    bench.history = {"a": SiloConnectionError("x"), "b": SiloConnectionError("x")}
    await bench.poll()
    assert bench.reads == ["a"]


async def test_against_the_server(silo: FakeSilo, monitor_client: SiloClient) -> None:
    tracker = SessionTracker()

    async def poll() -> SessionUpdate:
        return await tracker.reconcile(
            await monitor_client.sessions(), monitor_client.playback_history_entry, lambda: 1.0
        )

    session_id = silo.add_session()["session_id"]
    await poll()
    silo.end_session(session_id)
    assert told(await poll()) == []
    silo.respond(f"/admin/playback-history/{session_id}", {"end_reason": "expired"})
    assert told(await poll()) == [(EVENT_PLAYBACK_STOPPED, "expired")]


# --------------------------------------------------------------- reread gate


def test_cues_of_one_moment_share_a_read() -> None:
    gate = RereadGate()
    assert gate.request(100) == REREAD_SETTLE
    assert gate.request(100.03) is None
    assert gate.timer_fired(100.5)
    gate.read_started()


def test_request_waits_for_the_cooldown() -> None:
    gate = RereadGate()
    gate.request(100)
    assert gate.timer_fired(100.5)
    gate.read_started()
    # Asked for while that read is under way: it may be too old already.
    assert gate.request(101) == REREAD_COOLDOWN - 0.5
    assert gate.timer_fired(110.5)


def test_any_read_satisfies_a_request() -> None:
    gate = RereadGate()
    gate.request(100)
    gate.read_started()
    assert not gate.timer_fired(100.5)
    assert gate.request(101) == REREAD_SETTLE
