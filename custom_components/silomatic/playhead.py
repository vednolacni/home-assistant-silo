"""Where a playback is, as a media player shows it.

The frontend counts on by itself from a position and the moment it was measured.
``Playhead`` gives it a new pair only when the old one is wrong, because a new
state for every report would fill the database. The clock is passed in and this
module does not import Home Assistant, so every case can be tested on its own.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Final

from .markers import MAX_CARRY
from .models import SiloSession

#: Seconds the reported position may differ from the expected one before it is
#: taken over. Below it the frontend's own clock is still right.
TOLERANCE: Final = 3.0
#: A change that is seen this many seconds after Home Assistant sent a pause or a
#: resume is its doing. The player has ten to confirm, and a poll can follow later.
COMMAND_WINDOW: Final = 20.0


class Playhead:
    """Follow the position of the session that a player shows."""

    def __init__(self) -> None:
        """Start without a session."""
        self.measured_at: datetime | None = None
        self._position: float | None = None
        #: Session, file and pause state of the last update.
        self._playback: tuple[str, str | None, bool] | None = None
        #: Position and time that the server gave in the last update.
        self._report: tuple[float, datetime | None] | None = None
        #: When the pause state of the session changed.
        self._changed_at: datetime | None = None
        #: Whether Home Assistant sent the last pause or resume.
        self._commanded = False
        #: A position from before a pause or a resume, which the server repeats
        #: until the player reports again.
        self._outdated: float | None = None

    @property
    def position(self) -> int | None:
        """Whole seconds from the beginning of the title."""
        return None if self._position is None else int(self._position)

    def update(
        self, session: SiloSession, now: datetime, commanded_at: datetime | None = None
    ) -> None:
        """Take over what the server says, if it left the expected course.

        ``commanded_at`` is when Home Assistant last sent this session a pause or a
        resume.
        """
        if session.position is None:
            self._playback = self._position = self.measured_at = None
            return
        playback = (session.session_id, session.media_file_id, session.is_paused)
        before, self._playback = self._playback, playback
        report = (session.position, session.position_updated_at)
        last_report, self._report = self._report, report
        measured_at = min(session.position_updated_at or now, now)

        if before is None or before[0] != session.session_id:
            self._changed_at = None
        elif before[2] != session.is_paused:
            # The server writes the time of a pause or a resume into the row. An
            # event can come with the old row, and then only this moment is known.
            stamped = last_report is not None and last_report[1] != report[1]
            self._changed_at = measured_at if stamped else now
            self._commanded = (
                commanded_at is not None and (now - commanded_at).total_seconds() <= COMMAND_WINDOW
            )
        if self._changed_at is not None:
            # Counting from an older report would count the pause as playback.
            measured_at = max(measured_at, self._changed_at)

        position = session.position
        if (
            before is not None
            and before[:2] == playback[:2]
            and last_report is not None
            and self._position is not None
            and self.measured_at is not None
        ):
            expected = self._position
            if not before[2]:
                expected += (measured_at - self.measured_at).total_seconds()
            behind = expected - session.position
            if before == playback:
                if abs(behind) <= TOLERANCE or (behind > 0 and self._is_outdated(session)):
                    return
            elif last_report[0] <= session.position and TOLERANCE < behind <= MAX_CARRY:
                # A pause or a resume from Home Assistant brings no position. The
                # server gives the last report the new time, although the player
                # went on for up to 20 seconds after it. Someone who jumped back
                # is before the last report instead.
                position = min(expected, session.duration or expected)
        self._outdated = None if position == session.position else session.position
        self._position = position
        self.measured_at = measured_at

    def _is_outdated(self, session: SiloSession) -> bool:
        """Whether a position that is behind is still from before the pause or the resume.

        One with a later time is a report of its own. The player says that it stands
        there: it was paused with its remote, which the server hears of only seconds
        later, or it does not go on.
        """
        if self._outdated is None or session.position is None or self._changed_at is None:
            return False
        reported_at = session.position_updated_at
        if reported_at and reported_at > self._changed_at + timedelta(seconds=TOLERANCE):
            return False
        # The server can have a newer report from before the change than the one that
        # was known here, and gives it the time of the change as well. If the change
        # came from the player, a newer position is what the player said with it.
        return session.position == self._outdated or (
            self._commanded and session.position > self._outdated
        )
