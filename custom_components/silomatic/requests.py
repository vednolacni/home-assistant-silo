"""Decide what changed among the media requests of a server.

A server has no channel that announces a request, so the open ones are read
again and again and two readings are compared. This module does the comparing
and shapes a request for events and responses. It does not import Home
Assistant.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Final

from .const import (
    EVENT_REQUEST_APPROVED,
    EVENT_REQUEST_AVAILABLE,
    EVENT_REQUEST_DECLINED,
    EVENT_REQUEST_FAILED,
    EVENT_REQUEST_SUBMITTED,
)
from .models import SiloProfile, parse_datetime

VIEW_NEEDS_APPROVAL: Final = "needs_approval"
VIEW_IN_PROGRESS: Final = "in_progress"
#: Views that hold every request somebody still waits for. A request moves from
#: the first to the second, so reading them in this order cannot miss it.
OPEN_VIEWS: Final = (VIEW_NEEDS_APPROVAL, VIEW_IN_PROGRESS)
#: Every view of the server's request list.
REQUEST_VIEWS: Final = (*OPEN_VIEWS, "failed", "done")
#: Largest page the server gives. Older requests are not read.
MAX_REQUESTS: Final = 50

_NEVER: Final = datetime.min.replace(tzinfo=UTC)


class RequestState(StrEnum):
    """Where a request stands, from its ``status`` and ``outcome`` together."""

    PENDING = "pending"
    APPROVED = "approved"
    AVAILABLE = "available"
    DECLINED = "declined"
    CANCELLED = "cancelled"
    FAILED = "failed"


_ACTIVE_STATES: Final = {
    "pending": RequestState.PENDING,
    "approved": RequestState.APPROVED,
    "queued": RequestState.APPROVED,
    "downloading": RequestState.APPROVED,
    "completed": RequestState.AVAILABLE,
}
_CLOSED_STATES: Final = {
    "declined": RequestState.DECLINED,
    "cancelled": RequestState.CANCELLED,
    "failed": RequestState.FAILED,
}
#: Events by the state a request reached. A cancelled request is none: the
#: person who asked withdrew it.
_EVENTS: Final = {
    RequestState.PENDING: EVENT_REQUEST_SUBMITTED,
    RequestState.APPROVED: EVENT_REQUEST_APPROVED,
    RequestState.AVAILABLE: EVENT_REQUEST_AVAILABLE,
    RequestState.DECLINED: EVENT_REQUEST_DECLINED,
    RequestState.FAILED: EVENT_REQUEST_FAILED,
}
_STATE_VIEWS: Final = {
    RequestState.PENDING: VIEW_NEEDS_APPROVAL,
    RequestState.APPROVED: VIEW_IN_PROGRESS,
}


def request_state(row: Mapping[str, Any]) -> RequestState | None:
    """Tell where a request stands, None for words this version does not know."""
    outcome, status = row.get("outcome"), row.get("status")
    if not isinstance(outcome, str) or not isinstance(status, str):
        return None
    if outcome == "active":
        return _ACTIVE_STATES.get(status)
    return _CLOSED_STATES.get(outcome)


def _created(row: Mapping[str, Any]) -> datetime:
    return parse_datetime(row.get("created_at")) or _NEVER


def page_rows(page: Any) -> list[dict[str, Any]]:
    """Requests of one page of the server's list that can be told apart."""
    rows = page.get("items") if isinstance(page, dict) else None
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict) and row.get("id")]


def has_more(page: Any) -> bool:
    """Whether the server holds more requests than the page shows."""
    details = page.get("page") if isinstance(page, dict) else None
    return isinstance(details, dict) and details.get("has_more") is True


@dataclass(frozen=True, slots=True)
class RequestReading:
    """The requests one look at the open views showed."""

    requests: Mapping[str, dict[str, Any]] = field(default_factory=dict)
    #: For a view that had more requests than its page: when the oldest one
    #: shown was made. The server lists the newest first.
    floors: Mapping[str, datetime] = field(default_factory=dict)

    @classmethod
    def from_pages(cls, pages: Mapping[str, Any]) -> RequestReading:
        """Join the pages of the views, given in the order they were read."""
        requests: dict[str, dict[str, Any]] = {}
        floors: dict[str, datetime] = {}
        for view, page in pages.items():
            rows = page_rows(page)
            requests.update((str(row["id"]), row) for row in rows)
            if rows and has_more(page):
                floors[view] = min(_created(row) for row in rows)
        return cls(requests, floors)

    def may_have_hidden(self, row: Mapping[str, Any]) -> bool:
        """Whether a request this reading lacks may only have missed the page."""
        state = request_state(row)
        floor = self.floors.get(_STATE_VIEWS[state]) if state in _STATE_VIEWS else None
        return floor is not None and _created(row) <= floor


@dataclass(frozen=True, slots=True)
class RequestNews:
    """Something that happened to a request."""

    event_type: str
    request: dict[str, Any]


def compare(before: RequestReading | None, after: RequestReading) -> list[RequestNews]:
    """Tell what happened between two readings, the oldest request first.

    The first reading is the baseline and tells nothing. A request that was
    not there before is news when it waits for a decision or was approved
    right away. Steps that both happened between the readings are one event,
    for the last of them. A request that is missing from ``after`` tells
    nothing here: its outcome has to be looked up.
    """
    if before is None:
        return []
    news: list[RequestNews] = []
    for request_id, row in after.requests.items():
        state = request_state(row)
        event_type = _EVENTS.get(state) if state is not None else None
        if event_type is None:
            continue
        known = before.requests.get(request_id)
        if known is None:
            if state not in _STATE_VIEWS or before.may_have_hidden(row):
                continue
        elif state is RequestState.PENDING or request_state(known) is state:
            continue
        news.append(RequestNews(event_type, row))
    news.sort(key=lambda item: _created(item.request))
    return news


class RequestTracker:
    """Follow the open requests, and find out how those that left ended."""

    def __init__(self) -> None:
        """Start without a baseline."""
        self.reading: RequestReading | None = None
        #: Requests that left the open views, as they were last seen there.
        self._waiting: dict[str, dict[str, Any]] = {}
        #: Those a look at the newest requests of all did not find.
        self._swept: set[str] = set()
        #: The one request the last question was about, if it was about one.
        self._asked: str | None = None

    @property
    def waiting(self) -> bool:
        """Whether the outcome of a request is still to be looked up."""
        return bool(self._waiting)

    def read(self, pages: Mapping[str, Any]) -> list[RequestNews]:
        """Take a new reading of the open views and return what is news."""
        before, after = self.reading, RequestReading.from_pages(pages)
        self.reading = after
        if before is not None:
            for request_id, row in before.requests.items():
                if request_id not in after.requests:
                    self._waiting[request_id] = row
                    self._swept.discard(request_id)
        for request_id in after.requests:
            self._forget(request_id)
        return compare(before, after)

    def question(self) -> dict[str, str] | None:
        """Filters of the one request that tells most about those that left.

        Several at once are most likely among the newest requests of the whole
        list. A single one, or one that is not, is searched for by the id its
        title has at TMDB, which finds it whatever became of it.
        """
        self._asked = None
        if not self._waiting:
            return None
        if len(self._waiting.keys() - self._swept) > 1:
            return {}
        self._asked, row = next(iter(self._waiting.items()))
        return {"q": str(row.get("tmdb_id") or row.get("title") or self._asked)}

    def answer(self, page: Any) -> list[RequestNews]:
        """Take the answer to the last question and return what is news."""
        found = {str(row["id"]): row for row in page_rows(page) if str(row["id"]) in self._waiting}
        news = compare(
            RequestReading({request_id: self._waiting[request_id] for request_id in found}),
            RequestReading(found),
        )
        for request_id in found:
            self._forget(request_id)
        if self._asked is None:
            self._swept.update(self._waiting)
        else:
            # Searched for and not there: the request was deleted.
            self._forget(self._asked)
        return news

    def _forget(self, request_id: str) -> None:
        self._waiting.pop(request_id, None)
        self._swept.discard(request_id)


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _identifier(value: Any) -> str | None:
    return str(value) if value else None


def _number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def requester(
    row: Mapping[str, Any], profiles: Mapping[tuple[str, str], SiloProfile]
) -> str | None:
    """Name who made a request: the profile, else the account, else nobody."""
    user_id = _identifier(row.get("requested_by_user_id"))
    profile_id = _identifier(row.get("requested_by_profile_id"))
    if user_id is None:
        return None
    if profile_id is not None:
        profile = profiles.get((user_id, profile_id))
        # A profile without a name of its own carries its id instead.
        if profile is not None and profile.name != profile_id:
            return profile.name
    return next(
        (
            profile.username
            for profile in profiles.values()
            if profile.user_id == user_id and profile.username
        ),
        None,
    )


def _described(row: Mapping[str, Any], requested_by: str | None) -> dict[str, Any]:
    return {
        "request_id": str(row.get("id") or ""),
        "title": _text(row.get("title")),
        "year": _number(row.get("year")) or None,
        "media_type": _text(row.get("media_type")),
        "status": _text(row.get("status")),
        "outcome": _text(row.get("outcome")),
        "requested_by": requested_by,
    }


def request_event_data(row: Mapping[str, Any], requested_by: str | None) -> dict[str, Any]:
    """Describe a request in an event payload."""
    data = _described(row, requested_by)
    data["requested_by_profile_id"] = _identifier(row.get("requested_by_profile_id"))
    data["requested_by_user_id"] = _identifier(row.get("requested_by_user_id"))
    listed = row.get("seasons")
    seasons = [
        season
        for season in (listed if isinstance(listed, Iterable) else ())
        if _number(season) is not None
    ]
    if seasons:
        data["seasons"] = seasons
    return data


def request_summary(row: Mapping[str, Any], requested_by: str | None) -> dict[str, Any]:
    """Describe a request in the response of an action.

    Pictures and everything about the download servers stay out.
    """
    summary = _described(row, requested_by)
    summary["created_at"] = _text(row.get("created_at"))
    download = row.get("download")
    if isinstance(download, dict):
        progress = {
            "percent": _number(download.get("percent")),
            "phase": _text(download.get("phase")),
        }
        summary["download"] = {key: value for key, value in progress.items() if value is not None}
    return {key: value for key, value in summary.items() if value is not None}
