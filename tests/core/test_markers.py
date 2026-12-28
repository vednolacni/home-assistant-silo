"""Where the credits begin, and when a session reaches them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from custom_components.silomatic.api import SiloClient
from custom_components.silomatic.markers import (
    MAX_CARRY,
    MAX_READS,
    NO_MARKERS,
    READ_RETRY,
    REWIND,
    CreditsTracker,
    Markers,
    read_markers,
)
from custom_components.silomatic.models import SiloSession
from tests.fake_silo import FakeSilo

START = 5000.0

# --------------------------------------------------------------------- markers


async def test_the_version_that_plays_decides(silo: FakeSilo, admin_client: SiloClient) -> None:
    silo.add_marked_item(
        "Granite Tide", content_id="m1", credits_start=5000, versions={"70": 6200.5, "71": None}
    )
    owner = silo.profiles[silo.owner["id"]][0]["id"]

    markers = read_markers(await admin_client.catalog_item(owner, "m1"))

    assert markers.credits_start("70") == 6200.5
    assert markers.credits_start("71") == 5000
    assert markers.credits_start("elsewhere") == 5000
    assert markers.credits_start(None) == 5000


@pytest.mark.parametrize(
    "item",
    [
        None,
        {},
        {"credits": None, "versions": None},
        {"credits": {"end": 10}},
        {"credits": {"start": "5000"}},
        {"credits": {"start": True}},
        {"credits": {"start": float("nan")}},
        {"credits": {"start": -1}},
        # At the very start nobody can cross it.
        {"credits": {"start": 0}},
        {"versions": [None, {"credits": {"start": 5}}, {"file_id": "70"}]},
        # The opening is another marker.
        {"intro": {"start": 10, "end": 60}},
    ],
)
def test_no_usable_marker(item: Any) -> None:
    assert read_markers(item) == NO_MARKERS
    assert read_markers(item).credits_start("70") is None


# ---------------------------------------------------------------------- timing


class Bench:
    """A tracker with one session and a clock a test controls."""

    def __init__(self, interval: float = 10) -> None:
        self.tracker = CreditsTracker(interval)
        self.now = 100.0
        self.fields: dict[str, Any] = {
            "session_id": "a",
            "media_item_id": "m1",
            "media_file_id": "70",
            "is_paused": False,
        }

    @property
    def utcnow(self) -> datetime:
        return datetime(2026, 12, 20, 20, tzinfo=UTC) + timedelta(seconds=self.now)

    def report(self, position: float | None = None, *, age: float = 0, **fields: Any) -> int:
        """A new measurement, or without a position a change that brings none."""
        self.fields.update(fields)
        if position is not None:
            measured = self.utcnow - timedelta(seconds=age)
            self.fields["position_seconds"] = position
            self.fields["position_updated_at"] = measured.isoformat()
        session = SiloSession.from_api(self.fields)
        return len(self.tracker.update([session], self.now, self.utcnow))

    def learn(self, start: float | None = START) -> int:
        self.tracker.learn("a", self.fields["media_item_id"], Markers(start))
        return len(self.tracker.due(self.now))

    def wait(self, seconds: float) -> int:
        self.now += seconds
        return len(self.tracker.due(self.now))

    @property
    def wanted(self) -> tuple[str, str] | None:
        return self.tracker.wanted(self.now)

    @property
    def delay(self) -> float | None:
        return self.tracker.next_delay(self.now)

    @property
    def outdated(self) -> bool:
        return self.tracker.outdated(self.now)


@pytest.fixture
def bench() -> Bench:
    return Bench()


def test_the_timer_is_set_for_the_moment(bench: Bench) -> None:
    assert bench.report(START - 40, age=10) == 0
    assert bench.learn() == 0
    # The report is ten seconds old, so the player is ten seconds further.
    assert bench.delay == pytest.approx(30)

    assert bench.wait(29) == 0
    assert bench.wait(1) == 1
    assert bench.wait(5) == 0
    assert bench.delay is None


def test_what_is_reported(bench: Bench) -> None:
    bench.report(START - 10)
    bench.learn()
    bench.now += 10

    (reached,) = bench.tracker.due(bench.now)

    assert reached.credits_start == START
    assert reached.session.position == START
    assert reached.session.session_id == "a"


def test_a_report_that_is_already_past_the_start(bench: Bench) -> None:
    """Polling is slow: the first report after the crossing announces it."""
    bench.report(START - 200)
    bench.learn()
    assert bench.delay is None  # too far to know

    bench.now += 210
    assert bench.report(START + 10) == 1
    assert bench.report(START + 11) == 0


def test_a_pause_stops_the_clock(bench: Bench) -> None:
    bench.report(START - 20)
    bench.learn()
    bench.now += 10

    assert bench.report(is_paused=True) == 0
    assert bench.delay is None
    assert bench.wait(3600) == 0

    # The frame of the resume may carry the old measurement. The pause between
    # them was no playback.
    assert bench.report(is_paused=False) == 0
    assert bench.delay == pytest.approx(10)
    assert bench.wait(10) == 1


def test_a_seek_past_the_start_while_paused_counts_when_it_goes_on(bench: Bench) -> None:
    bench.report(START - 500)
    bench.learn()

    assert bench.report(START + 5, is_paused=True) == 0
    assert bench.wait(60) == 0
    assert bench.report(START + 5, is_paused=False) == 1


def test_a_seek_sets_the_timer_anew(bench: Bench) -> None:
    bench.report(START - 30)
    bench.learn()
    assert bench.delay == pytest.approx(30)

    bench.report(START - 1000)
    assert bench.delay is None
    bench.report(START - 5)
    assert bench.delay == pytest.approx(5)
    # Over the start in one jump.
    assert bench.report(START + 100) == 1


def test_again_only_after_going_back(bench: Bench) -> None:
    bench.report(START - 5)
    bench.learn()
    assert bench.wait(5) == 1

    # A late report lies a little before the start. That is no second crossing.
    assert bench.report(START - REWIND + 1) == 0
    assert bench.wait(REWIND) == 0
    assert bench.report(START + 20) == 0

    assert bench.report(START - 60) == 0
    assert bench.wait(59) == 0
    assert bench.wait(1) == 1


def test_a_file_with_later_credits_is_no_way_back(bench: Bench) -> None:
    bench.report(START - 5)
    bench.tracker.learn("a", "m1", Markers(START, {"71": START + 100}))
    assert bench.wait(5) == 1

    # Before the credits of this file, but the viewer only changed the version.
    assert bench.report(START + 10, media_file_id="71") == 0
    assert bench.delay is None
    assert bench.report(START + 95) == 0
    assert bench.wait(10) == 0

    assert bench.report(START + 100 - REWIND - 1) == 0  # still after what was announced
    assert bench.report(START - REWIND - 1) == 0
    assert bench.report(START + 95) == 0
    assert bench.wait(5) == 1


def test_a_session_that_starts_inside_the_credits(bench: Bench) -> None:
    assert bench.report(START + 5) == 0
    assert bench.learn() == 0
    assert bench.wait(30) == 0
    assert bench.report(START + 40) == 0

    # Going back and reaching them is a crossing like any other.
    assert bench.report(START - 10) == 0
    assert bench.wait(10) == 1


def test_a_slow_answer_does_not_hide_the_crossing(bench: Bench) -> None:
    """The title was seen before the credits, whatever the read took."""
    bench.report(START - 3)

    bench.now += 8

    assert bench.learn() == 1


def test_a_new_title_in_the_same_session(bench: Bench) -> None:
    bench.report(START - 5)
    bench.learn()
    assert bench.wait(5) == 1

    assert bench.wanted is None
    # It starts where the last one ended: beyond the start is not a crossing.
    assert bench.report(START + 50, media_item_id="m2") == 0
    assert bench.wanted == ("a", "m2")
    assert bench.learn(START) == 0

    assert bench.report(10, media_item_id="m3") == 0
    bench.learn(40)
    assert bench.wait(30) == 1

    # Back to the first title, which is still known.
    bench.report(START - 5, media_item_id="m1")
    assert bench.wanted is None
    assert bench.wait(5) == 1


def test_another_file_of_the_title(bench: Bench) -> None:
    bench.report(5990)
    bench.tracker.learn("a", "m1", Markers(START, {"71": 6000.0}))
    assert bench.delay is None  # inside the credits of the first file

    bench.report(media_file_id="71")

    assert bench.wait(10) == 1


def test_a_player_that_vanished_does_not_walk_into_the_credits(bench: Bench) -> None:
    bench.report(START - MAX_CARRY - 10)
    bench.learn()

    assert bench.delay is None
    for _ in range(30):
        bench.now += 10
        assert bench.report() == 0
        assert not bench.outdated


def test_a_prediction_from_an_old_report_only_asks_for_a_new_one() -> None:
    bench = Bench(interval=300)
    bench.report(START - 250)
    bench.learn()
    assert bench.delay == pytest.approx(250)
    assert bench.wait(249) == 0
    assert not bench.outdated

    assert bench.wait(1) == 0
    assert bench.outdated
    # Asked once, and nothing waits for the answer.
    assert not bench.outdated
    assert bench.delay is None

    assert bench.report(START + 0.6) == 1
    assert not bench.outdated
    assert bench.wait(300) == 0
    assert bench.delay is None


def test_a_pause_nobody_reported_is_found_out_before_the_event() -> None:
    bench = Bench(interval=300)
    bench.report(START - 250)
    bench.learn()

    assert bench.wait(250) == 0
    assert bench.outdated
    # The viewer had stopped the film 20 seconds after the report.
    assert bench.report(START - 230, is_paused=True) == 0
    assert not bench.outdated
    assert bench.delay is None
    assert bench.wait(3600) == 0
    assert not bench.outdated

    assert bench.report(START - 40, is_paused=False) == 0
    assert bench.delay == pytest.approx(40)
    assert bench.wait(40) == 1
    assert not bench.outdated


def test_a_read_that_brings_nothing_new_is_not_repeated() -> None:
    """The player has not reported since, and no timer spins until it does."""
    bench = Bench(interval=300)
    bench.report(START - 250)
    bench.learn()
    bench.wait(250)
    assert bench.outdated

    for _ in range(5):
        assert bench.report() == 0
        assert not bench.outdated
        assert bench.delay is None
        bench.now += 20
    # The same report after a pause is still the same.
    bench.report(is_paused=True)
    bench.report(is_paused=False)
    assert not bench.outdated
    assert bench.delay is None

    # The viewer went back meanwhile: a new report, so a new question.
    assert bench.report(START - 100) == 0
    assert bench.delay == pytest.approx(100)
    assert bench.wait(100) == 0
    assert bench.outdated


def test_a_session_that_is_gone_is_not_asked_for() -> None:
    bench = Bench(interval=300)
    bench.report(START - 250)
    bench.learn()
    bench.tracker.update([], bench.now, bench.utcnow)
    bench.wait(250)

    assert bench.delay is None
    assert not bench.outdated


@pytest.mark.parametrize("credits_start", [1000.0, 1013.0, 1034.0, 1059.0, 1290.0])
@pytest.mark.parametrize("age", [0, 25])
@pytest.mark.parametrize("interval", [10, 60, 120, 300])
def test_the_event_is_on_time_at_every_interval(
    interval: int, age: int, credits_start: float
) -> None:
    """Steady playback, with reports that are new or a while old when they are read.

    The clock of the bench is the true position. A read takes a second.
    """
    bench = Bench(interval)
    began = bench.now
    events: list[float] = []
    asked = 0

    def read() -> None:
        position = max(0.0, bench.now - began - age)
        events.extend([bench.now - began] * bench.report(position, age=age))

    read()
    bench.learn(credits_start)
    polled = bench.now
    for _ in range(1000):
        if bench.now - began > credits_start + 2 * interval:
            break
        waits = [polled + interval - bench.now]
        if (delay := bench.delay) is not None:
            waits.append(delay)
        events.extend([bench.now - began + min(waits)] * bench.wait(min(waits)))
        if bench.outdated:
            asked += 1
            bench.now += 1
            read()
        elif bench.now >= polled + interval:
            polled = bench.now
            read()
    else:
        pytest.fail("a timer spins")

    (moment,) = events
    assert credits_start - 0.5 <= moment <= credits_start + 1.5
    assert asked <= (interval > 10)


def test_an_old_report_is_carried_a_minute_at_most(bench: Bench) -> None:
    assert bench.report(START - 100, age=7200) == 0
    assert bench.learn() == 0
    assert bench.wait(600) == 0
    assert not bench.outdated


def test_a_clock_that_is_behind_the_server(bench: Bench) -> None:
    bench.report(START - 20, age=-30)
    bench.learn()

    assert bench.delay == pytest.approx(20)


def test_nothing_to_go_by(bench: Bench) -> None:
    assert bench.report() == 0
    assert bench.learn() == 0
    assert bench.wait(100) == 0
    assert bench.delay is None

    bench.report(START - 5)
    bench.learn(None)
    assert bench.wait(10) == 0
    assert bench.delay is None


def test_every_title_is_wanted_once(bench: Bench) -> None:
    bench.report(10)
    assert bench.wanted == ("a", "m1")
    bench.tracker.learn("a", "m1", NO_MARKERS)
    bench.report(20)
    assert bench.wanted is None

    # An answer for a session that is gone is dropped.
    bench.tracker.update([], bench.now, bench.utcnow)
    bench.tracker.learn("a", "m1", Markers(5.0))
    bench.tracker.failed("a", "m1", bench.now)
    assert bench.wanted is None
    assert bench.tracker.due(bench.now) == []


def test_a_read_that_failed_is_repeated_after_a_while(bench: Bench) -> None:
    bench.report(START - 100)
    assert bench.tracker.next_read(bench.now) is None  # wanted at once
    bench.tracker.failed("a", "m1", bench.now)

    assert bench.wanted is None
    assert bench.tracker.next_read(bench.now) == READ_RETRY
    bench.wait(READ_RETRY - 1)
    assert bench.wanted is None
    bench.wait(1)
    assert bench.wanted == ("a", "m1")

    bench.report(START - 20)
    assert bench.learn() == 0
    assert bench.tracker.next_read(bench.now) is None
    assert bench.wait(20) == 1


def test_a_title_is_given_up_after_some_failures(bench: Bench) -> None:
    """Every title has reads of its own, and so has the next session."""
    bench.report(10)
    for _ in range(MAX_READS):
        assert bench.wanted == ("a", "m1")
        bench.tracker.failed("a", "m1", bench.now)
        bench.wait(READ_RETRY)
    assert bench.wanted is None
    assert bench.tracker.next_read(bench.now) is None

    bench.report(10, media_item_id="m2")
    assert bench.wanted == ("a", "m2")
    bench.report(10, media_item_id="m1")
    assert bench.wanted is None

    bench.tracker.update([], bench.now, bench.utcnow)
    bench.report(10)
    assert bench.wanted == ("a", "m1")
