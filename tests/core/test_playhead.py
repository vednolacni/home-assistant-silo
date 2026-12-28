"""Where a playback is, from what the server says about it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from custom_components.silomatic.markers import MAX_CARRY
from custom_components.silomatic.models import SiloSession
from custom_components.silomatic.playhead import COMMAND_WINDOW, TOLERANCE, Playhead

START = datetime(2026, 12, 27, 15, 5, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


class Player:
    """A session whose row the test writes, and the playhead that reads it."""

    def __init__(self) -> None:
        self.head = Playhead()
        #: When Home Assistant last sent a pause or a resume.
        self.commanded: float | None = None
        self.row: dict[str, Any] = {
            "session_id": "s1",
            "media_file_id": "f1",
            "file_duration": 730,
            "is_paused": False,
        }

    def read(self, now: float, **changes: Any) -> tuple[int | None, float | None]:
        """Read the row at ``now``. Returns the position and when it was measured."""
        if "updated_at" in changes:
            changes["updated_at"] = at(changes["updated_at"]).isoformat()
        self.row.update(changes)
        commanded = None if self.commanded is None else at(self.commanded)
        self.head.update(SiloSession.from_api(self.row), at(now), commanded)
        measured = self.head.measured_at
        return self.head.position, (measured - START).total_seconds() if measured else None

    def shown(self, now: float) -> float:
        """What the frontend shows, which counts on while something plays."""
        assert self.head.position is not None and self.head.measured_at is not None
        if self.row["is_paused"]:
            return self.head.position
        return self.head.position + (at(now) - self.head.measured_at).total_seconds()


@pytest.fixture
def player() -> Player:
    """A playback that was read when it began, and after 40 seconds."""
    player = Player()
    assert player.read(0, position_seconds=0.0, updated_at=0) == (0, 0)
    assert player.read(40, position_seconds=39.1, updated_at=39.1) == (0, 0)
    return player


def test_a_position_as_expected_changes_nothing() -> None:
    player = Player()
    assert player.read(3, position_seconds=100.0, updated_at=0) == (100, 0)
    assert player.read(12, position_seconds=111.0, updated_at=10) == (100, 0)
    assert player.read(23, position_seconds=120.0 + TOLERANCE, updated_at=20) == (100, 0)


@pytest.mark.parametrize("position", [900.0, 20.0])
def test_a_jump_is_taken_over(player: Player, position: float) -> None:
    assert player.read(51, position_seconds=position, updated_at=50) == (position, 50)


def test_a_player_that_stands_still_does_not_count_on(player: Player) -> None:
    """It goes on to report, always the same position."""
    for now in (50, 60, 70):
        assert player.read(now, position_seconds=43.2, updated_at=now) == (43, now)


# ------------------------------------------------------------ pause and resume


def test_a_pause_from_home_assistant_does_not_go_back(player: Player) -> None:
    """As seen on a real server: the old position comes with the time of the pause."""
    assert player.read(49, is_paused=True, updated_at=48.8) == (48, 48.8)
    # Every read repeats it until the player reports again.
    assert player.read(51, updated_at=48.8) == (48, 48.8)
    assert player.read(59, position_seconds=48.4, updated_at=58.8) == (48, 48.8)

    assert player.read(70, is_paused=False, updated_at=69.9) == (48, 69.9)
    assert player.shown(80) == pytest.approx(58.1, abs=1)


def test_a_resume_before_the_player_reported_again(player: Player) -> None:
    player.read(49, is_paused=True, updated_at=48.8)

    position, measured_at = player.read(52, is_paused=False, updated_at=52)

    assert (position, measured_at) == (48, 52)
    assert player.read(54) == (48, 52)
    assert player.read(62, position_seconds=58.8, updated_at=62) == (48, 52)


def test_a_report_that_was_not_known_here_can_be_outdated(player: Player) -> None:
    """As seen on a real TV: the server had a newer one, and gave it the time of the pause."""
    player.commanded = 64.9
    # The event has what was read here last, 26 seconds behind.
    assert player.read(65, is_paused=True) == (65, 65)
    assert player.read(65.5, position_seconds=55.2, updated_at=64.9) == (65, 65)
    assert player.read(70) == (65, 65)
    assert player.read(75, position_seconds=65.2, updated_at=65.6) == (65, 65)

    player.commanded = 79.9
    assert player.read(80, is_paused=False, updated_at=79.9) == (65, 79.9)
    assert player.shown(90) == pytest.approx(75.1, abs=1)


def test_a_quick_pause_and_resume(player: Player) -> None:
    player.commanded = 64.9
    assert player.read(65, is_paused=True) == (65, 65)
    player.commanded = 66.9
    assert player.read(67, is_paused=False) == (65, 67)
    assert player.read(67.5, position_seconds=55.2, updated_at=66.9) == (65, 67)
    assert player.read(77.5, position_seconds=75.3, updated_at=77.1) == (65, 67)


def test_a_jump_back_before_the_pause(player: Player) -> None:
    """A position before the last known one cannot be an older report."""
    player.commanded = 48.9
    assert player.read(49, is_paused=True) == (49, 49)
    assert player.read(49.5, position_seconds=20.0, updated_at=48.9) == (20, 49)


def test_a_small_jump_back_before_the_pause(player: Player) -> None:
    """It looks like an older report until the player repeats it."""
    player.commanded = 64.9
    assert player.read(65, is_paused=True) == (65, 65)
    assert player.read(65.7, position_seconds=57.0, updated_at=65.6) == (65, 65)
    assert player.read(85, updated_at=84) == (57, 84)


@pytest.mark.parametrize("commanded", [None, 58 - COMMAND_WINDOW - 1])
def test_a_pause_on_the_remote_is_corrected_at_once(
    player: Player, commanded: float | None
) -> None:
    """As seen on a real TV: the event has the last position, the row the right one."""
    player.commanded = commanded
    assert player.read(58, is_paused=True) == (58, 58)
    assert player.read(58.5, position_seconds=50.2, updated_at=58) == (50, 58)


def test_a_pause_on_the_remote_brings_its_position(player: Player) -> None:
    assert player.read(49, position_seconds=47.6, is_paused=True, updated_at=48.7) == (47, 48.7)
    assert player.read(59, position_seconds=47.6, updated_at=58.7) == (47, 48.7)


def test_a_pause_on_the_remote_that_comes_late(player: Player) -> None:
    """As seen on a real TV: the app tells the server up to ten seconds later."""
    # The event has the last position, and the player seems to have gone on.
    assert player.read(58, is_paused=True) == (58, 58)
    # Its next report says where it stopped.
    assert player.read(69, position_seconds=50.2, updated_at=68) == (50, 68)
    assert player.read(79, position_seconds=50.2, updated_at=78) == (50, 68)


def test_a_late_pause_without_live_updates(player: Player) -> None:
    """The first row with the pause looks like one from Home Assistant."""
    assert player.read(60, position_seconds=50.2, is_paused=True, updated_at=58) == (58, 58)
    assert player.read(65) == (58, 58)
    # The player says the same again: it does stand there.
    assert player.read(70, updated_at=68) == (50, 68)
    assert player.read(80, updated_at=78) == (50, 68)


def test_the_time_of_the_pause_can_follow_its_event(player: Player) -> None:
    """First the event with the old row, then the row with the new time."""
    assert player.read(49, is_paused=True) == (49, 49)
    assert player.read(49.3, updated_at=48.8) == (49, 49)
    assert player.read(59, position_seconds=48.4, updated_at=58.8) == (49, 49)


def test_a_player_that_does_not_go_on_after_a_resume(player: Player) -> None:
    player.read(49, is_paused=True, updated_at=48.8)
    assert player.read(52, is_paused=False, updated_at=52) == (48, 52)
    for now in (62, 72):
        assert player.read(now, updated_at=now) == (39, now)


def test_an_event_without_a_new_row(player: Player) -> None:
    """Then nothing but the moment of the event is known."""
    assert player.read(49, is_paused=True) == (49, 49)
    assert player.read(60, is_paused=False) == (49, 60)
    assert player.read(61) == (49, 60)


def test_a_pause_that_was_noticed_late(player: Player) -> None:
    """Without live updates the row is read seconds after the pause."""
    assert player.read(58, is_paused=True, updated_at=48.8) == (48, 48.8)


def test_going_back_and_pausing_at_once(player: Player) -> None:
    """The position is new, and before the last one that was reported."""
    assert player.read(49, position_seconds=12.0, is_paused=True, updated_at=48.8) == (12, 48.8)


def test_a_jump_during_a_pause(player: Player) -> None:
    player.read(49, is_paused=True, updated_at=48.8)
    assert player.read(60, position_seconds=300.0, updated_at=59) == (300, 59)
    assert player.read(70, is_paused=False, updated_at=70) == (300, 70)


def test_an_old_report_is_not_counted_on_for_long() -> None:
    """A player that was silent for minutes may have stood still."""
    player = Player()
    player.read(0, position_seconds=100.0, updated_at=-MAX_CARRY - 60)
    assert player.read(1, is_paused=True) == (100, 1)


def test_the_position_ends_with_the_title() -> None:
    player = Player()
    player.read(0, position_seconds=715.0, updated_at=0)
    assert player.read(25, is_paused=True, updated_at=25) == (730, 25)


# --------------------------------------------------------------- other sessions


def test_another_session_starts_afresh(player: Player) -> None:
    """Its position is its own, also if one of the two is paused."""
    assert player.read(
        49, session_id="s2", position_seconds=5.0, is_paused=True, updated_at=44
    ) == (5, 44)


def test_another_file_of_the_session(player: Player) -> None:
    assert player.read(49, media_file_id="f2", position_seconds=39.1, updated_at=48) == (39, 48)


def test_a_session_without_a_position(player: Player) -> None:
    assert player.read(49, position_seconds=None) == (None, None)
    assert player.read(60, position_seconds=55.0, updated_at=59) == (55, 59)


def test_a_row_without_a_time_counts_from_now() -> None:
    player = Player()
    assert player.read(7, position_seconds=30.0) == (30, 7)


def test_a_time_ahead_of_ours_is_now() -> None:
    """The clocks of two machines differ."""
    player = Player()
    assert player.read(7, position_seconds=30.0, updated_at=9) == (30, 7)
