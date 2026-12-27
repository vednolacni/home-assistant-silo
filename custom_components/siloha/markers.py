"""When a session reaches the end credits.

Silo knows for some titles where the credits begin. ``CreditsTracker`` follows
the live sessions, works out where each one is between two reports, and says
when one crosses that point. The clock is passed in and this module does not
import Home Assistant, so every case can be tested on its own.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
import math
from typing import Any, Final

from .models import SiloSession

#: A viewer who goes back less than this many seconds before the credits did not
#: leave them. The reported position lags behind by up to half a minute, and a
#: late report must not make one crossing look like two.
REWIND: Final = 30.0
#: How long a position is carried forward without a new report, at least. A
#: player that vanished would otherwise walk into the credits on its own.
MAX_CARRY: Final = 60.0
#: Reads of a title during one session, when they fail for the moment only.
MAX_READS: Final = 3
#: Seconds between two of them.
READ_RETRY: Final = 60.0
#: Timers may fire a little early.
_TOLERANCE: Final = 0.25


@dataclass(frozen=True, slots=True)
class Markers:
    """Where the credits of a title begin, in seconds."""

    item: float | None = None
    #: By file id. A director's cut has its credits elsewhere.
    files: Mapping[str, float] = field(default_factory=dict)

    def credits_start(self, file_id: str | None) -> float | None:
        """Start for the file that plays, else the title's own, else None."""
        if file_id is not None and file_id in self.files:
            return self.files[file_id]
        return self.item


#: A title that has no markers, or that could not be read.
NO_MARKERS: Final = Markers()


def _credits(row: Any) -> float | None:
    marker = row.get("credits") if isinstance(row, Mapping) else None
    start = marker.get("start") if isinstance(marker, Mapping) else None
    if isinstance(start, bool) or not isinstance(start, (int, float)):
        return None
    return float(start) if math.isfinite(start) and start > 0 else None


def read_markers(item: Any) -> Markers:
    """Find the credits in the detail of a title."""
    if not isinstance(item, Mapping):
        return NO_MARKERS
    versions = item.get("versions")
    files = {
        str(version["file_id"]): start
        for version in (versions if isinstance(versions, list) else ())
        if isinstance(version, Mapping)
        and version.get("file_id")
        and (start := _credits(version)) is not None
    }
    return Markers(_credits(item), files)


@dataclass(frozen=True, slots=True)
class CreditsReached:
    """A session that crossed the start of the credits."""

    #: The session, at the position it is thought to be at now.
    session: SiloSession
    credits_start: float


@dataclass(slots=True)
class _Watch:
    """What is known about one session."""

    session: SiloSession
    #: Seconds a position is carried forward, see ``MAX_CARRY``.
    max_carry: float
    #: Markers of every title that was read during the session.
    titles: dict[str, Markers] = field(default_factory=dict)
    #: Reads of a title that failed, and when it may be read again.
    failures: dict[str, tuple[int, float]] = field(default_factory=dict)
    #: The last report: position and when the server measured it.
    report: tuple[float, datetime | None] | None = None
    #: Position at ``since`` on the local clock.
    position: float | None = None
    since: float = 0.0
    #: Seconds played since the last report.
    carried: float = 0.0
    #: Lowest position seen since the title began or the viewer went back.
    lowest: float = math.inf
    #: Start of the credits that was announced last, None when none was.
    fired_for: float | None = None

    @property
    def moving(self) -> bool:
        """Whether the position advances with the clock."""
        return (
            self.position is not None
            and not self.session.is_paused
            and self.carried < self.max_carry
        )

    @property
    def start(self) -> float | None:
        """Start of the credits of what plays, None when it is not known."""
        markers = self.titles.get(self.session.media_item_id or "", NO_MARKERS)
        return markers.credits_start(self.session.media_file_id)

    def at(self, now: float) -> float | None:
        """Position now, as far as it can be known."""
        if self.position is None or not self.moving:
            return self.position
        return self.position + min(max(0.0, now - self.since), self.max_carry - self.carried)

    def begin_title(self) -> None:
        """Forget where the title before this one was."""
        self.report = self.position = None
        self.carried = 0.0
        self.lowest = math.inf
        self.fired_for = None


class CreditsTracker:
    """Follow the sessions and tell when the credits of one begin."""

    def __init__(self, max_carry: float = MAX_CARRY) -> None:
        """Start without sessions.

        ``max_carry`` has to reach from one read of the sessions to the next.
        """
        self._watches: dict[str, _Watch] = {}
        self._max_carry = max_carry

    def update(
        self, sessions: Iterable[SiloSession], now: float, utcnow: datetime
    ) -> list[CreditsReached]:
        """Take over the live sessions. Returns those that reached the credits."""
        known, self._watches = self._watches, {}
        for session in sessions:
            watch = known.get(session.session_id) or _Watch(session, self._max_carry)
            self._watches[session.session_id] = watch
            self._note(watch, session, now, utcnow)
        return self.due(now)

    @staticmethod
    def _note(watch: _Watch, session: SiloSession, now: float, utcnow: datetime) -> None:
        """Move a watch to what its session says."""
        if session.media_item_id != watch.session.media_item_id:
            watch.begin_title()
        reached = watch.at(now)
        if watch.moving:
            watch.carried += max(0.0, now - watch.since)
        watch.session, watch.position, watch.since = session, reached, now
        if session.position is None:
            return
        report = (session.position, session.position_updated_at)
        # A change of the session does not always bring a new measurement. Then
        # the old one still stands, and what was played since is known better
        # here: its age would count a pause as playback.
        if report == watch.report:
            return
        watch.report = report
        watch.carried = 0.0
        watch.position = session.position
        if not session.is_paused and session.position_updated_at is not None:
            age = (utcnow - session.position_updated_at).total_seconds()
            watch.carried = min(max(0.0, age), watch.max_carry)
            watch.position += watch.carried

    def _unread(self) -> Iterator[tuple[float, str, str]]:
        """Titles to read: when, session id and content id."""
        for session_id, watch in self._watches.items():
            content_id = watch.session.media_item_id
            if content_id and content_id not in watch.titles:
                yield watch.failures.get(content_id, (0, -math.inf))[1], session_id, content_id

    def wanted(self, now: float) -> tuple[str, str] | None:
        """The next title to read now, as session id and content id."""
        for due, session_id, content_id in self._unread():
            if due <= now:
                return session_id, content_id
        return None

    def next_read(self, now: float) -> float | None:
        """Seconds until a title may be read again, None when none waits."""
        waits = [due - now for due, _, _ in self._unread() if due > now]
        return min(waits) if waits else None

    def learn(self, session_id: str, content_id: str, markers: Markers) -> None:
        """Keep the markers of a title as long as the session lives."""
        watch = self._watches.get(session_id)
        if watch is not None:
            watch.titles[content_id] = markers

    def failed(self, session_id: str, content_id: str, now: float) -> None:
        """Note a read that failed for the moment. After some the title is given up."""
        watch = self._watches.get(session_id)
        if watch is None:
            return
        count = watch.failures.get(content_id, (0, 0.0))[0] + 1
        watch.failures[content_id] = (count, now + READ_RETRY)
        if count >= MAX_READS:
            watch.titles[content_id] = NO_MARKERS

    def due(self, now: float) -> list[CreditsReached]:
        """Sessions that crossed the start of the credits by now."""
        reached: list[CreditsReached] = []
        for watch in self._watches.values():
            position, start = watch.at(now), watch.start
            if position is None:
                continue
            if watch.fired_for is not None:
                # Not measured against ``start``: another file of the title may
                # have its credits later, and the viewer never went back.
                if position >= watch.fired_for - REWIND:
                    continue
                watch.fired_for = None
                watch.lowest = position
            # Noted before the markers are known: a session that is first seen
            # inside the credits did not reach them.
            watch.lowest = min(watch.lowest, position)
            if (
                start is not None
                and not watch.session.is_paused
                and watch.lowest < start - _TOLERANCE
                and position >= start - _TOLERANCE
            ):
                watch.fired_for = start
                session = replace(watch.session, position=round(position, 1))
                reached.append(CreditsReached(session, start))
        return reached

    def next_delay(self, now: float) -> float | None:
        """Seconds until the next session reaches the credits, None when none will."""
        delays = [
            start - position
            for watch in self._watches.values()
            if watch.fired_for is None
            and watch.moving
            and (start := watch.start) is not None
            and (position := watch.at(now)) is not None
            and watch.lowest < start - _TOLERANCE
            and start - position <= watch.max_carry - watch.carried
        ]
        return max(0.0, min(delays)) if delays else None
