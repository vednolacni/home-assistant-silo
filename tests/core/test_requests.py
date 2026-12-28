"""Tests of the media requests: what changed, how they are shown, and the API calls.

The backups and the problem reports of the server, which the same
administrator looks after, are at the end.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
import itertools
from typing import Any

import pytest

from custom_components.silomatic.api import (
    SiloApiError,
    SiloAuthError,
    SiloClient,
    SiloConflictError,
    SiloNotFoundError,
    SiloPermissionError,
    SiloRateLimitError,
)
from custom_components.silomatic.backups import (
    BACKUP_BUSY_INTERVAL,
    BACKUP_BUSY_LIMIT,
    BACKUP_INTERVAL,
    BackupPace,
    has_problem,
    last_success,
    problem_details,
    refused_as_busy,
    warning_codes,
)
from custom_components.silomatic.hub import Capability, probe_key
from custom_components.silomatic.models import SiloProfile
from custom_components.silomatic.requests import (
    MAX_REQUESTS,
    OPEN_VIEWS,
    RequestReading,
    RequestState,
    RequestTracker,
    compare,
    has_more,
    page_rows,
    request_event_data,
    request_state,
    request_summary,
    requester,
)
from tests.fake_silo import MONITOR_SCOPES, FakeSilo

#: ``status`` and ``outcome`` of a request, by where it stands.
STATES: dict[str, tuple[str, str]] = {
    "pending": ("pending", "active"),
    "approved": ("approved", "active"),
    "queued": ("queued", "active"),
    "downloading": ("downloading", "active"),
    "available": ("completed", "active"),
    "declined": ("pending", "declined"),
    "cancelled": ("pending", "cancelled"),
    "failed": ("approved", "failed"),
}
OPEN = ("pending", "approved", "queued", "downloading")
#: The event for reaching a state from one that is not the same.
REACHED = {
    "approved": "request_approved",
    "queued": "request_approved",
    "downloading": "request_approved",
    "available": "request_available",
    "declined": "request_declined",
    "failed": "request_failed",
}


def row(state: str = "pending", request_id: str = "1", **fields: Any) -> dict[str, Any]:
    """A request the way the server lists it."""
    status, outcome = STATES[state]
    return {
        "id": request_id,
        "title": "Granite Tide",
        "year": 2024,
        "media_type": "movie",
        "status": status,
        "outcome": outcome,
        "seasons": [],
        "tmdb_id": f"90{request_id}",
        "created_at": f"2026-12-20T12:00:{int(request_id):02d}.000Z",
        **fields,
    }


def page(*rows: dict[str, Any], more: bool = False) -> dict[str, Any]:
    """A page of the server's list, the newest first."""
    ordered = sorted(rows, key=lambda item: item["created_at"], reverse=True)
    return {"items": ordered, "page": {"has_more": more}}


def reading(*rows: dict[str, Any]) -> RequestReading:
    """A reading of these requests, whatever view they would be in."""
    return RequestReading({item["id"]: item for item in rows})


def views(*rows: dict[str, Any], more: bool = False) -> dict[str, Any]:
    """Both open views of a server that holds these requests."""
    waiting = [item for item in rows if request_state(item) is RequestState.PENDING]
    running = [item for item in rows if request_state(item) is RequestState.APPROVED]
    return {"needs_approval": page(*waiting, more=more), "in_progress": page(*running)}


def told(news: list[Any]) -> list[tuple[str, str]]:
    """The type and the request of each piece of news."""
    return [(item.event_type, item.request["id"]) for item in news]


# ---------------------------------------------------------------------- states


def test_every_state_is_known() -> None:
    """Status and outcome together tell where a request stands."""
    assert {name: str(request_state(row(name))) for name in STATES} == {
        "pending": "pending",
        "approved": "approved",
        "queued": "approved",
        "downloading": "approved",
        "available": "available",
        "declined": "declined",
        "cancelled": "cancelled",
        "failed": "failed",
    }


@pytest.mark.parametrize(
    "fields", [{"status": "paused"}, {"outcome": "merged"}, {"status": None}, {"outcome": 3}]
)
def test_unknown_words_are_no_state_and_no_news(fields: dict[str, Any]) -> None:
    """A newer server may use words this version has not heard of."""
    strange = row(**fields)
    assert request_state(strange) is None
    assert compare(reading(), reading(strange)) == []
    assert compare(reading(row()), reading(strange)) == []


# ------------------------------------------------------------------ comparison


def test_the_first_reading_tells_nothing() -> None:
    """What was there before the start is no news."""
    everything = [row(state, str(number)) for number, state in enumerate(STATES, 1)]
    assert compare(None, reading(*everything)) == []


@pytest.mark.parametrize(("before", "after"), list(itertools.product(STATES, STATES)))
def test_every_transition(before: str, after: str) -> None:
    """Only reaching another state counts, and a withdrawn request is no event."""
    same = request_state(row(before)) is request_state(row(after))
    expected = [] if same or after not in REACHED else [(REACHED[after], "1")]
    assert told(compare(reading(row(before)), reading(row(after)))) == expected


@pytest.mark.parametrize("state", list(STATES))
def test_a_request_that_was_not_there_before(state: str) -> None:
    """One that is new is submitted or was approved right away; an old one is no news."""
    expected = {
        "pending": [("request_submitted", "1")],
        "approved": [("request_approved", "1")],
        "queued": [("request_approved", "1")],
        "downloading": [("request_approved", "1")],
    }.get(state, [])
    assert told(compare(reading(), reading(row(state)))) == expected


def test_a_request_that_vanished_tells_nothing_by_itself() -> None:
    """Its outcome has to be looked up."""
    assert compare(reading(row()), reading()) == []


def test_news_comes_oldest_first() -> None:
    """The server lists the newest first; what happened is told in order."""
    news = compare(reading(row("pending", "2")), reading(row("approved", "2"), row(request_id="1")))
    assert told(news) == [("request_submitted", "1"), ("request_approved", "2")]


def test_an_old_request_that_moves_onto_a_full_page_is_not_new() -> None:
    """Fifty are read. When one of them goes, an older one takes its place."""
    before = RequestReading.from_pages(views(row(request_id="5"), row(request_id="4"), more=True))
    after = RequestReading.from_pages(views(row(request_id="4"), row(request_id="3"), more=True))
    assert compare(before, after) == []

    newer = RequestReading.from_pages(views(row(request_id="6"), row(request_id="5"), more=True))
    assert told(compare(before, newer)) == [("request_submitted", "6")]


# --------------------------------------------------------------------- tracker


def test_the_tracker_starts_with_a_baseline() -> None:
    """No news and no question after the first reading, however full it was."""
    tracker = RequestTracker()
    assert tracker.read(views(row(), row("approved", "2"))) == []
    assert tracker.question() is None
    assert not tracker.waiting


@pytest.mark.parametrize("before", OPEN)
@pytest.mark.parametrize("after", ["available", "declined", "cancelled", "failed"])
def test_a_request_that_left_is_looked_up(before: str, after: str) -> None:
    """One question by its TMDB id finds what became of a single request."""
    tracker = RequestTracker()
    tracker.read(views(row(before)))

    assert tracker.read(views()) == []
    assert tracker.question() == {"q": "901"}
    news = tracker.answer(page(row(after)))

    assert told(news) == ([(REACHED[after], "1")] if after in REACHED else [])
    assert not tracker.waiting
    assert tracker.question() is None


def test_several_that_left_need_one_question() -> None:
    """The newest requests of all are likely to hold them."""
    tracker = RequestTracker()
    tracker.read(views(row(request_id="1"), row(request_id="2")))
    tracker.read(views())

    assert tracker.question() == {}
    news = tracker.answer(page(row("declined", "2"), row("available", "1"), row("failed", "9")))

    assert told(news) == [("request_available", "1"), ("request_declined", "2")]
    assert not tracker.waiting


def test_those_the_newest_do_not_hold_are_searched_one_by_one() -> None:
    """Never more than one question after a reading, and each ends the wait for one."""
    tracker = RequestTracker()
    tracker.read(views(row(request_id="1"), row(request_id="2")))
    tracker.read(views())
    tracker.question()
    assert tracker.answer(page(row("available", "9"))) == []
    assert tracker.waiting

    assert tracker.question() == {"q": "902"}
    assert told(tracker.answer(page(row("available", "2")))) == [("request_available", "2")]
    tracker.read(views())
    assert tracker.question() == {"q": "901"}
    # Not found although it was searched for: it was deleted.
    assert tracker.answer(page()) == []
    assert not tracker.waiting


def test_a_question_without_an_answer_is_asked_again() -> None:
    """A failed look-up loses nothing."""
    tracker = RequestTracker()
    tracker.read(views(row()))
    tracker.read(views())
    assert tracker.question() == {"q": "901"}
    assert tracker.read(views()) == []
    assert tracker.question() == {"q": "901"}


def test_a_request_that_comes_back_is_no_longer_looked_up() -> None:
    """A failed request that is tried again is open again."""
    tracker = RequestTracker()
    tracker.read(views(row("approved")))
    tracker.read(views())
    assert tracker.waiting
    assert told(tracker.read(views(row("approved")))) == [("request_approved", "1")]
    assert not tracker.waiting


def test_a_request_pushed_off_a_full_page_is_no_news() -> None:
    """The look-up finds it as it was."""
    tracker = RequestTracker()
    tracker.read(views(row(request_id="1")))
    assert told(tracker.read(views(row(request_id="2"), more=True))) == [("request_submitted", "2")]
    assert tracker.question() == {"q": "901"}
    assert tracker.answer(page(row(request_id="1"))) == []


def test_a_title_is_searched_when_there_is_no_tmdb_id() -> None:
    """The server searches titles as well."""
    tracker = RequestTracker()
    tracker.read(views(row(tmdb_id="")))
    tracker.read(views())
    assert tracker.question() == {"q": "Granite Tide"}


@pytest.mark.parametrize("broken", [None, [], {}, {"items": None}, {"items": ["x", {"id": ""}]}])
def test_pages_that_make_no_sense_hold_no_requests(broken: Any) -> None:
    """A malformed answer is an empty one."""
    assert page_rows(broken) == []
    assert has_more(broken) is False


# ----------------------------------------------------------------- description


PROFILES = {
    profile.key: profile
    for profile in (
        SiloProfile("1", "marta", "p1", "Marta"),
        SiloProfile("1", "marta", "p2", "Kids"),
        SiloProfile("2", None, "p9", "p9"),
    )
}


@pytest.mark.parametrize(
    ("user_id", "profile_id", "name"),
    [
        ("1", "p2", "Kids"),
        # A profile the directory does not know, or none at all: the account.
        ("1", "p7", "marta"),
        ("1", None, "marta"),
        # Profile ids repeat across accounts.
        ("2", "p1", None),
        # Nothing but an id is known.
        ("2", "p9", None),
        ("3", "p1", None),
        (None, "p1", None),
    ],
)
def test_who_asked(user_id: str | None, profile_id: str | None, name: str | None) -> None:
    """The profile's name, else the account's, and never an id in its place."""
    asked = row(requested_by_user_id=user_id, requested_by_profile_id=profile_id)
    assert requester(asked, PROFILES) == name


def test_the_data_of_an_event() -> None:
    """Names and ids of the people, and nothing about pictures or servers."""
    asked = row(
        "approved",
        media_type="series",
        seasons=[1, 2],
        requested_by_user_id="1",
        requested_by_profile_id="p2",
        poster_url="/api/v2/artwork/requests/1",
        targets=[{"id": "7"}],
    )
    assert request_event_data(asked, "Kids") == {
        "request_id": "1",
        "title": "Granite Tide",
        "year": 2024,
        "media_type": "series",
        "seasons": [1, 2],
        "status": "approved",
        "outcome": "active",
        "requested_by": "Kids",
        "requested_by_profile_id": "p2",
        "requested_by_user_id": "1",
    }
    assert "seasons" not in request_event_data(row(), None)


def test_the_row_of_a_response() -> None:
    """Only what is known, and of a download no more than how far it is."""
    asked = row(
        "downloading",
        year=0,
        poster_url="/api/v2/artwork/requests/1",
        download={"percent": 40, "phase": "downloading", "bytes_left": 5, "downloads": 1},
    )
    assert request_summary(asked, None) == {
        "request_id": "1",
        "title": "Granite Tide",
        "media_type": "movie",
        "status": "downloading",
        "outcome": "active",
        "created_at": "2026-12-20T12:00:01.000Z",
        "download": {"percent": 40, "phase": "downloading"},
    }


# ----------------------------------------------------------------------- probe


@pytest.mark.parametrize(
    ("status", "granted"),
    [
        (400, True),
        (404, True),
        (409, True),
        (422, True),
        (500, True),
        (503, True),
        (403, False),
        (405, False),
        (501, False),
    ],
)
async def test_the_answer_to_an_impossible_decision_tells_who_may_decide(
    silo: FakeSilo, admin_client: SiloClient, status: int, granted: bool
) -> None:
    """Whatever the server finds wrong with the request, it admitted the key first."""
    silo.fail("/admin/requests/*/approve", status)

    access = await probe_key(admin_client)

    assert (Capability.REQUEST_DECISIONS in access.capabilities) is granted


@pytest.mark.parametrize(("status", "error"), [(401, SiloAuthError), (429, SiloRateLimitError)])
async def test_a_decision_probe_that_settles_nothing_ends_the_probe(
    silo: FakeSilo, admin_client: SiloClient, status: int, error: type[SiloApiError]
) -> None:
    """A rejected key and a full bucket say nothing about the right."""
    silo.fail("/admin/requests/*/approve", status)
    with pytest.raises(error):
        await probe_key(admin_client)


async def test_the_probe_decides_nothing(silo: FakeSilo, admin_client: SiloClient) -> None:
    """Requests that wait for a decision still wait afterwards."""
    waiting = silo.add_request()
    await probe_key(admin_client)
    assert (waiting["status"], waiting["outcome"]) == ("pending", "active")
    assert [sent.status for sent in silo.requests_to("/admin/requests/*/approve")] == [404]


async def test_no_scope_admits_a_decision_or_a_backup(
    silo: FakeSilo, make_client: Callable[..., SiloClient]
) -> None:
    """The monitoring scope reads the requests and counts the reports, no more."""
    access = await probe_key(make_client(silo.add_key(scopes=MONITOR_SCOPES)))

    assert {Capability.REQUESTS, Capability.ISSUES} <= access.capabilities
    assert not {Capability.REQUEST_DECISIONS, Capability.BACKUPS} & access.capabilities


# ------------------------------------------------------------------------- API


async def test_reading_requests(silo: FakeSilo, monitor_client: SiloClient) -> None:
    """The views share out the requests; the newest come first."""
    first = silo.add_request("Paper Harbor")
    second = silo.add_request("Granite Tide")
    running = silo.add_request("Northern Lights", status="downloading")
    failed = silo.add_request("Quiet Fields", outcome="failed", status="approved")
    done = silo.add_request("Salt Road", status="completed")

    async def ids(**filters: Any) -> list[str]:
        return [item["id"] for item in page_rows(await monitor_client.admin_requests(**filters))]

    assert await ids(view="needs_approval", limit=MAX_REQUESTS) == [second["id"], first["id"]]
    assert await ids(view="in_progress") == [running["id"]]
    assert await ids(view="failed") == [failed["id"]]
    assert await ids(view="done") == [done["id"]]
    assert await ids(q=failed["tmdb_id"]) == [failed["id"]]
    assert len(await ids()) == 5
    short = await monitor_client.admin_requests(view="needs_approval", limit=1)
    assert has_more(short)
    assert await monitor_client.request_counts() == {
        "done": 1,
        "failed": 1,
        "in_progress": 1,
        "needs_approval": 2,
        "requests_enabled": True,
    }


async def test_a_request_from_beginning_to_end(silo: FakeSilo, admin_client: SiloClient) -> None:
    """The tracker and the client together, against a server that moves on."""
    tracker = RequestTracker()

    async def look() -> list[tuple[str, str]]:
        news = tracker.read(
            {view: await admin_client.admin_requests(view=view) for view in OPEN_VIEWS}
        )
        filters = tracker.question()
        if filters is not None:
            news += tracker.answer(await admin_client.admin_requests(**filters))
        return told(news)

    assert await look() == []
    movie, other = silo.add_request(), silo.add_request("Paper Harbor")
    assert await look() == [
        ("request_submitted", movie["id"]),
        ("request_submitted", other["id"]),
    ]
    await admin_client.decide_request(movie["id"], "approve")
    await admin_client.decide_request(other["id"], "decline", reason="Too long")
    assert other["outcome_reason"] == "Too long"
    assert sorted(await look()) == [
        ("request_approved", movie["id"]),
        ("request_declined", other["id"]),
    ]
    movie["status"] = "downloading"
    assert await look() == []
    movie["status"] = "completed"
    assert await look() == [("request_available", movie["id"])]
    assert await look() == []


async def test_decisions_the_server_refuses(
    silo: FakeSilo, admin_client: SiloClient, monitor_client: SiloClient
) -> None:
    """Each refusal has an error of its own, and none is sent twice."""
    asked = silo.add_request()
    with pytest.raises(SiloPermissionError):
        await monitor_client.decide_request(asked["id"], "approve")
    with pytest.raises(SiloNotFoundError):
        await admin_client.decide_request("999", "approve")
    await admin_client.decide_request(asked["id"], "decline")
    silo.clear_requests()
    with pytest.raises(SiloConflictError) as err:
        await admin_client.decide_request(asked["id"], "approve")
    assert err.value.code == "conflict"
    assert len(silo.requests) == 1


async def test_a_decision_is_one_of_two_and_its_id_stays_one_segment(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """Neither can lead to another operation of the server."""
    with pytest.raises(ValueError, match="unknown decision"):
        await admin_client.decide_request("1", "retry")
    assert silo.requests == []
    with pytest.raises(SiloNotFoundError):
        await admin_client.decide_request("1/retry?", "approve")


# --------------------------------------------------------------------- backups


def report(
    *codes: str, status: str = "complete", kind: str = "nightly", **fields: Any
) -> dict[str, Any]:
    """A report on the backups with these warnings."""
    return {
        "enabled": True,
        "busy": False,
        "last_run": {
            "kind": kind,
            "status": status,
            "finished_at": "2026-12-20T03:04:00.000Z",
        },
        "last_success_at": "2026-12-20T03:04:00.000Z",
        "warnings": [{"code": code, "message": "words of the server"} for code in codes],
        **fields,
    }


@pytest.mark.parametrize(
    ("document", "problem"),
    [
        ({}, None),
        (report(), False),
        (report(status="complete_with_warnings"), False),
        (report("no_recent_backup"), True),
        (report("a_code_of_tomorrow"), True),
        (report(status="failed"), True),
        (report(status="interrupted"), True),
        (report(last_run=None), False),
        # Switched off on purpose, with what follows from it.
        (report("disabled", "no_recent_backup", enabled=False), False),
        (report("disabled", "destination_unavailable"), False),
        (report("disabled", enabled=False, status="failed"), False),
        # A backup somebody started by hand may still fail.
        (report("disabled", enabled=False, status="failed", kind="manual"), True),
    ],
)
def test_what_counts_as_a_backup_problem(document: dict[str, Any], problem: bool | None) -> None:
    """Every warning and every failed run, unless the backups are switched off."""
    assert has_problem(document) is problem


def test_the_details_of_the_backups() -> None:
    """Codes only: the server's texts are English and may name paths."""
    finished = datetime(2026, 12, 20, 3, 4, tzinfo=UTC)
    document = report("no_recent_backup", status="failed")
    assert problem_details(document) == {
        "warnings": ["no_recent_backup"],
        "last_run_status": "failed",
        "last_run_finished": finished,
    }
    assert last_success(document) == finished
    assert problem_details({}) == {"warnings": []}
    assert last_success({"last_success_at": "0001-01-01T00:00:00Z"}) is None
    assert last_success({}) is None
    assert warning_codes({"warnings": [None, {"code": 3}, {"code": "disabled"}]}) == ["disabled"]


def test_the_pace_of_reading_the_backups() -> None:
    """Every minute while the server is at work, but not for longer than an hour."""
    pace = BackupPace()
    rest, busy = report(), report(busy=True)
    assert pace.next_interval(rest, 0) == BACKUP_INTERVAL
    assert pace.next_interval(busy, 100) == BACKUP_BUSY_INTERVAL
    assert pace.next_interval(busy, 99 + BACKUP_BUSY_LIMIT) == BACKUP_BUSY_INTERVAL
    assert pace.next_interval(busy, 100 + BACKUP_BUSY_LIMIT) == BACKUP_INTERVAL
    assert pace.next_interval(rest, 200 + BACKUP_BUSY_LIMIT) == BACKUP_INTERVAL
    # The next backup has an hour of its own.
    assert pace.next_interval(busy, 300 + BACKUP_BUSY_LIMIT) == BACKUP_BUSY_INTERVAL


def test_a_started_backup_is_followed_before_the_report_shows_it() -> None:
    """The first report after the start may be too early. It counts once."""
    pace = BackupPace()
    pace.started()
    assert pace.next_interval(report(), 0) == BACKUP_BUSY_INTERVAL
    assert pace.next_interval(report(), 60) == BACKUP_INTERVAL


def test_why_a_backup_was_refused() -> None:
    """The server has one problem for "running" and for "paused"."""
    assert refused_as_busy("conflict", report(busy=True))
    # It may have finished in the meantime.
    assert refused_as_busy("conflict", report())
    assert not refused_as_busy("conflict", report("key_not_confirmed"))
    assert not refused_as_busy("capability_not_configured", report())


async def test_starting_a_backup(silo: FakeSilo, admin_client: SiloClient) -> None:
    """The server answers at once and works on; a second one is refused meanwhile."""
    started = await admin_client.start_backup()
    assert started["status"] == "in_progress"
    assert (await admin_client.backups())["busy"] is True
    with pytest.raises(SiloConflictError) as err:
        await admin_client.start_backup()
    assert err.value.code == "conflict"

    silo.finish_backup("failed")
    assert has_problem(await admin_client.backups()) is True


async def test_problem_reports(silo: FakeSilo, monitor_client: SiloClient) -> None:
    """Three counters and whether viewers may report at all."""
    assert await monitor_client.issue_counts() == silo.issue_counts
