"""Decide what happened to the live playback sessions.

Two sources tell about sessions: the list of ``GET /admin/sessions`` and the
lifecycle events of the socket. ``SessionTracker`` merges them into one map and
says which transitions are worth an event. Time and server reads are passed in,
and this module does not import Home Assistant, so every rule can be tested on
its own.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
import logging
from typing import Any, Final

from .api import SiloAuthError, SiloError, SiloNotFoundError
from .const import (
    EVENT_PLAYBACK_PAUSED,
    EVENT_PLAYBACK_RESUMED,
    EVENT_PLAYBACK_STARTED,
    EVENT_PLAYBACK_STOPPED,
    MISSING_GRACE,
)
from .models import SiloSession

_LOGGER = logging.getLogger(__name__)

#: Ended session ids remembered so a stale list cannot bring one back.
MAX_ENDED: Final = 200
#: A session that left the list without a history entry is kept this long. It
#: may be moving to another server. The bound is ours; the contract has none.
HISTORY_WAIT: Final = 120.0
#: History entries read in one pass. The rest wait for the next one.
MAX_HISTORY_READS: Final = 10

#: Cues to read the list again arrive in bursts; one read answers them all.
REREAD_SETTLE: Final = 0.5
#: Shortest time between two reads that were asked for.
REREAD_COOLDOWN: Final = 10.0

HistoryReader = Callable[[str], Awaitable[Mapping[str, Any]]]
Clock = Callable[[], float]


@dataclass(frozen=True, slots=True)
class SessionEvent:
    """One transition to announce."""

    event_type: str
    session: SiloSession
    end_reason: str | None = None


@dataclass(slots=True)
class SessionUpdate:
    """A new session map and what led to it."""

    sessions: dict[str, SiloSession]
    events: list[SessionEvent] = field(default_factory=list)
    #: Ids that are no longer held.
    ended: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class FrameOutcome:
    """What one frame of the ``sessions`` channel asks for."""

    update: SessionUpdate | None = None
    #: The frame does not say enough: the list has to be read.
    reread: bool = False


def _sequence(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class SessionTracker:
    """The live sessions, merged from list reads and socket events."""

    def __init__(self) -> None:
        """Start without sessions."""
        self.sessions: dict[str, SiloSession] = {}
        # Monotonic time of the last lifecycle event received per session.
        self._event_seen: dict[str, float] = {}
        # Monotonic time a held session was first missing from the list.
        self._missing: dict[str, float] = {}
        # Monotonic time the history was last asked about a missing session.
        self._checked: dict[str, float] = {}
        self._ended: dict[str, None] = {}
        # What plays when the integration starts did not start now.
        self._announce = False

    def _is_fresh(self, session_id: str, now: float) -> bool:
        seen = self._event_seen.get(session_id)
        return seen is not None and now - seen < MISSING_GRACE

    # ------------------------------------------------------------ list reads

    async def reconcile(
        self, rows: Iterable[Mapping[str, Any]], read_history: HistoryReader, clock: Clock
    ) -> SessionUpdate:
        """Apply a complete list of sessions.

        A session that is missing from it may have ended or may be moving
        between servers. Its history entry decides, so ``read_history`` is
        asked first. Frames may be handled while that read is under way.
        Raises ``SiloAuthError`` when the key was rejected.
        """
        listed = [SiloSession.from_api(row) for row in rows]
        reasons = await self._read_ends({row.session_id for row in listed}, read_history, clock)
        return self._merge(listed, reasons, clock())

    async def _read_ends(
        self, listed: set[str], read_history: HistoryReader, clock: Clock
    ) -> dict[str, str]:
        """Ask the history why sessions left the list. Returns the final answers."""
        now = clock()
        missing = [
            session_id
            for session_id in self.sessions
            if session_id not in listed and not self._is_fresh(session_id, now)
        ]
        # Those that waited longest for an answer come first.
        missing.sort(key=lambda session_id: self._checked.get(session_id, float("-inf")))
        reasons: dict[str, str] = {}
        for session_id in missing[:MAX_HISTORY_READS]:
            self._checked[session_id] = clock()
            try:
                entry = await read_history(session_id)
            except SiloAuthError:
                raise
            except SiloNotFoundError:
                continue  # not ended yet
            except SiloError as err:
                # The same would meet the other reads. The next pass asks again.
                _LOGGER.debug("Reading the end of a Silo session failed: %s", err)
                break
            reason = entry.get("end_reason")
            if isinstance(reason, str) and reason:
                reasons[session_id] = reason
        return reasons

    def _merge(
        self, listed: Iterable[SiloSession], reasons: Mapping[str, str], now: float
    ) -> SessionUpdate:
        merged: dict[str, SiloSession] = {}
        for session in listed:
            if not session.session_id or session.session_id in self._ended:
                continue
            previous = self.sessions.get(session.session_id)
            if (
                previous is not None
                and previous.lifecycle_seq > session.lifecycle_seq
                and (session.lifecycle_seq or self._is_fresh(session.session_id, now))
            ):
                # An event already decided the pause state. A row that carries
                # an older sequence is stale; a row without one (older
                # servers) is trusted again once the event is no longer fresh.
                session = replace(
                    session,
                    is_paused=previous.is_paused,
                    lifecycle_seq=previous.lifecycle_seq,
                )
            merged[session.session_id] = session
            self._missing.pop(session.session_id, None)
        final: dict[str, str | None] = {}
        for session_id, session in self.sessions.items():
            if session_id in merged:
                continue
            since = self._missing.setdefault(session_id, now)
            if session_id in reasons:
                final[session_id] = reasons[session_id]
                self._remember_ended(session_id)
            elif self._is_fresh(session_id, now) or now - since < HISTORY_WAIT:
                # A list that was read before a fresh event must not drop its
                # session, and one that is moving comes back.
                merged[session_id] = session
        return self._replace(merged, final)

    # ---------------------------------------------------------------- frames

    def handle_frame(self, frame: Mapping[str, Any], now: float) -> FrameOutcome:
        """Apply one frame of the ``sessions`` channel."""
        event = frame.get("event")
        data = frame.get("data")
        if frame.get("type") != "event" or not isinstance(data, Mapping):
            # A snapshot and ``sessions.replaced`` carry no data.
            return FrameOutcome(reread=True)
        session_id = str(data.get("session_id") or "")
        if not session_id:
            return FrameOutcome(reread=True)
        current = dict(self.sessions)

        if event == "session.stopped":
            self._remember_ended(session_id)
            if current.pop(session_id, None) is None:
                return FrameOutcome()
            reason = data.get("end_reason")
            return FrameOutcome(
                self._replace(current, {session_id: reason if isinstance(reason, str) else None})
            )

        if event not in ("session.started", "session.paused", "session.resumed"):
            return FrameOutcome(reread=True)
        if session_id in self._ended:
            return FrameOutcome()
        sequence = _sequence(data.get("seq"))
        previous = current.get(session_id)
        row = data.get("session")
        if isinstance(row, Mapping):
            session = SiloSession.from_api(row)
            if session.lifecycle_seq < sequence:
                session = replace(session, lifecycle_seq=sequence)
        elif previous is not None:
            session = replace(
                previous, is_paused=data.get("state") == "paused", lifecycle_seq=sequence
            )
        else:
            return FrameOutcome(reread=True)
        if not session.session_id:
            return FrameOutcome()
        if previous is not None and previous.lifecycle_seq > session.lifecycle_seq:
            return FrameOutcome()  # an older event that arrived late
        current[session.session_id] = session
        self._event_seen[session.session_id] = now
        self._missing.pop(session.session_id, None)
        return FrameOutcome(self._replace(current, {}))

    # ----------------------------------------------------------- transitions

    def _remember_ended(self, session_id: str) -> None:
        self._ended[session_id] = None
        while len(self._ended) > MAX_ENDED:
            self._ended.pop(next(iter(self._ended)))

    def _replace(
        self, new: dict[str, SiloSession], reasons: Mapping[str, str | None]
    ) -> SessionUpdate:
        """Take over a new session map and tell what changed."""
        old = self.sessions
        update = SessionUpdate(new, ended=[key for key in old if key not in new])
        if self._announce:
            for session_id, session in new.items():
                previous = old.get(session_id)
                if previous is None:
                    update.events.append(SessionEvent(EVENT_PLAYBACK_STARTED, session))
                elif previous.is_paused != session.is_paused:
                    # Another file of the same session is no new playback: the
                    # server may switch versions while it goes on.
                    event_type = (
                        EVENT_PLAYBACK_PAUSED if session.is_paused else EVENT_PLAYBACK_RESUMED
                    )
                    update.events.append(SessionEvent(event_type, session))
            for session_id in update.ended:
                update.events.append(
                    SessionEvent(EVENT_PLAYBACK_STOPPED, old[session_id], reasons.get(session_id))
                )
        self._announce = True
        for session_id in update.ended:
            for marks in (self._event_seen, self._missing, self._checked):
                marks.pop(session_id, None)
        self.sessions = new
        return update


class RereadGate:
    """Remember that a read was asked for until one starts.

    Home Assistant's own request for a refresh is dropped when data is pushed in
    before it ran, which is what every session event does. This gate keeps the
    request, joins the cues of one moment into one read, and lets any read that
    starts after a request satisfy it.
    """

    def __init__(self) -> None:
        """Start with nothing asked for."""
        self._wanted = False
        self._timer = False
        self._last = float("-inf")

    def request(self, now: float) -> float | None:
        """Ask for a read. Returns the delay of the timer to start, if any."""
        self._wanted = True
        if self._timer:
            return None
        self._timer = True
        return max(REREAD_SETTLE, self._last + REREAD_COOLDOWN - now)

    def timer_fired(self, now: float) -> bool:
        """Whether the read is still needed when the timer ends."""
        self._timer = False
        if not self._wanted:
            return False
        self._last = now
        return True

    def read_started(self) -> None:
        """Note that a read begins, whatever caused it."""
        self._wanted = False
