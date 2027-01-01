"""An in-memory fake of the Silo server's native API (v2), for tests.

``FakeSilo`` serves real HTTP and WebSocket on 127.0.0.1 through aiohttp's test
server, so the code under test talks to it the way it talks to Silo. It does
not import the integration. Its state is kept in plain dictionaries shaped like
the API's own rows, which a test reads and changes freely, and every request
it receives is recorded.

    async with FakeSilo() as silo:
        key = silo.add_key(scopes=MONITOR_SCOPES)
        silo.add_session(media_title="Granite Tide")
        ...  # point the client at silo.url
        assert silo.requests_to("/admin/sessions")[-1].bearer == key

The behavior follows the published contract (OpenAPI 3.1) and the server's
documentation:

* errors are ``application/problem+json`` documents whose ``type`` ends in the
  problem identifier, with a matching ``X-Request-ID`` header;
* API keys are bearer credentials. An unscoped key reaches what its owner may,
  a scoped key only what its scopes admit (403 ``permission_denied``
  elsewhere), and administrator operations need a key of an administrator;
* profile operations read ``X-Profile-Id`` and answer 422 without it where it
  is required. A profile key always acts as its own profile;
* a query parameter the operation does not declare is a 422
  ``validation_failed``, and collections page with ``limit`` and ``cursor``;
* session commands keep a ledger per session: a replayed identity answers 200,
  a stale sequence 409 with ``X-Silo-Latest-Sequence``;
* the events socket takes a single-use ticket as a subprotocol, greets with
  ``hello``, confirms with ``subscribed`` and closes with the documented codes.

Where the contract is silent the fake says so next to the code. Sample data is
invented. Only what the integration's client uses is implemented.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable, Iterable, Mapping
import contextlib
import copy
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from fnmatch import fnmatchcase
import inspect
import itertools
import json
import secrets
import time
from typing import Any, Final, Self
from urllib.parse import quote, unquote
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer

API_PREFIX: Final = "/api/v2"
EVENTS_PROTOCOL: Final = "silo.events.v2"
PROBLEM_BASE: Final = "https://siloserver.org/docs/api/v2/problems/"

MONITOR: Final = "admin:monitor:read"
CONTROL: Final = "admin:sessions:control"
#: Scopes of a key that watches playback and controls it.
MONITOR_SCOPES: Final = (MONITOR, CONTROL)
#: User scopes that open the events socket, with the channel each one gives.
EVENT_SCOPE_CHANNELS: Final = {
    "catalog:read": "catalog",
    "watch:read": "user_state",
    "notifications": "notifications",
}
#: Channels of a monitoring connection.
MONITOR_CHANNELS: Final = ("sessions", "catalog", "downloads")
#: Every user scope except ``libraries:read`` also admits the account reads.
ACCOUNT_SCOPES: Final = ("catalog:read", "watch:read", "watch:write", "notifications", "requests")
#: Scopes ``POST /admin/api-keys`` accepts.
KNOWN_SCOPES: Final = frozenset(
    {
        MONITOR,
        CONTROL,
        "admin:sessions:summary:read",
        "admin:catalog:paths",
        "admin:tv:refresh",
        "admin:users",
        "libraries:read",
        *ACCOUNT_SCOPES,
    }
)

CLOSE_ACCESS_CHANGED: Final = 4001
CLOSE_CREDENTIAL_INVALID: Final = 4002
CLOSE_LIFETIME_ENDED: Final = 4003
CLOSE_AUTHORITY_UNAVAILABLE: Final = 4004
CLOSE_POLICY_VIOLATION: Final = 1008

#: Problem identifier the server uses for a status when nothing more specific applies.
DEFAULT_PROBLEMS: Final = {
    400: "malformed_request",
    401: "unauthorized",
    403: "permission_denied",
    404: "not_found",
    406: "not_acceptable",
    409: "conflict",
    412: "precondition_failed",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_failed",
    428: "precondition_required",
    429: "rate_limited",
    500: "internal_error",
    501: "capability_unsupported",
    503: "dependency_unavailable",
}

_MAX_SEQUENCE: Final = 9007199254740991
_COMMANDS: Final = ("pause", "resume", "stop", "message")
_REQUEST_VIEWS: Final = ("done", "failed", "in_progress", "needs_approval")
_IMAGE_QUERY: Final = (
    "image_size",
    "poster_width",
    "backdrop_width",
    "logo_width",
    "still_width",
    "photo_width",
)
_CATALOG_QUERY: Final = (
    "source",
    "scope",
    "section_id",
    "library_id",
    "collection_id",
    "person_id",
    "q",
    "name_prefix",
    "match",
    "type",
    "genre",
    "status",
    "year_min",
    "year_max",
    "content_rating",
    "sort",
    "group",
    "skip_total",
    "limit",
    "cursor",
    "groups",
    "query_limit",
    "seek",
    *_IMAGE_QUERY,
)
#: Members of an item the administrator listing repeats when the item has them.
_LISTING_MEMBERS: Final = (
    "air_date",
    "content_rating",
    "episode_number",
    "first_air_date",
    "genres",
    "imdb_id",
    "last_air_date",
    "poster_url",
    "release_date",
    "season_number",
    "series_id",
    "series_title",
    "status",
    "tmdb_id",
    "tvdb_id",
    "year",
)
#: Members a history entry takes over from the row of the session it records.
_HISTORY_MEMBERS: Final = (
    "session_id",
    "user_id",
    "username",
    "profile_id",
    "media_file_id",
    "media_type",
    "media_title",
    "play_method",
    "started_at",
)
#: Members of a history entry that are null unless a test gives them.
_HISTORY_NULLS: Final = (
    "audio_decision",
    "client_ip",
    "client_name",
    "client_version",
    "compat_origin",
    "device_id",
    "device_platform",
    "episode_number",
    "library_id",
    "library_name",
    "measured_since",
    "measured_until",
    "output_container",
    "output_protocol",
    "paused_seconds",
    "played_seconds",
    "reporting_node",
    "routing_egress",
    "routing_egress_node_id",
    "routing_egress_node_name",
    "routing_execution",
    "routing_execution_node_id",
    "routing_execution_node_name",
    "season_number",
    "source_audio_channels",
    "source_audio_codec",
    "source_bitrate_kbps",
    "source_container",
    "source_hdr",
    "source_resolution",
    "source_video_codec",
    "source_video_range_type",
    "start_position_seconds",
    "stream_location",
    "subtitle",
    "target_audio_channels",
    "target_audio_codec",
    "target_bitrate_kbps",
    "target_resolution",
    "target_video_codec",
    "tone_map_mode",
    "transcode_hw_accel",
    "video_decision",
)
#: Catalog sort fields, with the item member each one orders by. These are the
#: words a real server took. It refused others, a plain "rating" among them.
_SORT_FIELDS: Final = {
    "title": "title",
    "year": "year",
    "release_date": "release_date",
    "last_air_date": "last_air_date",
    "added_at": "added_at",
    "rating_tmdb": "rating_tmdb",
    "rating_imdb": "rating_imdb",
    "content_rating": "content_rating",
    "runtime": "runtime",
}


def _listed(item: dict[str, Any]) -> dict[str, Any]:
    """An item as a list of the catalog or a Home row gives it.

    A real server names the day an episode airs ``release_date`` there. Only
    the details and the list of a season call it ``air_date``.
    """
    if item.get("type") != "episode" or "air_date" not in item:
        return item
    listed = {name: value for name, value in item.items() if name != "air_date"}
    listed["release_date"] = item["air_date"]
    return listed


def timestamp(moment: datetime | None = None) -> str:
    """Format an instant the way the API writes one: UTC with milliseconds."""
    moment = (moment or datetime.now(UTC)).astimezone(UTC)
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{moment.microsecond // 1000:03d}Z"


class _Problem(Exception):
    """An error answer in the making."""

    def __init__(
        self,
        status: int,
        code: str | None = None,
        detail: str | None = None,
        *,
        errors: list[dict[str, str]] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(f"{status} {code}")
        self.status = status
        self.code = code or DEFAULT_PROBLEMS.get(status, "error")
        self.detail = detail or f"The fake Silo server answered {status}."
        self.errors = errors
        self.headers = dict(headers or {})


def _invalid(location: str, code: str, detail: str) -> _Problem:
    """Build the 422 the server answers for one bad field.

    ``location`` follows the contract (``query.*``, ``body.*``, ``header.*``).
    The contract does not list the values of ``errors[].code``; apart from
    ``required`` they are this fake's own words.
    """
    return _Problem(
        422,
        "validation_failed",
        "The request did not pass validation; see errors.",
        errors=[{"location": location, "code": code, "detail": detail}],
    )


def _forbidden(detail: str = "This credential may not use the operation.") -> _Problem:
    return _Problem(403, "permission_denied", detail)


def _encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"o": offset}).encode()).decode().rstrip("=")


def _decode_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        offset = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))["o"]
    except (ValueError, KeyError, TypeError):
        offset = None
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise _Problem(400, "invalid_cursor", "The cursor is not one this server issued.")
    return offset


def _plain_path(raw_path: str) -> bool:
    """Whether a path is written the plain way a scoped key must use.

    The allowlist is checked against the path as sent, so a scoped key is
    refused a path with an escaped slash or dot, an escaped character that
    needs no escape, a dot segment, a doubled slash or a trailing slash.
    """
    if "//" in raw_path or raw_path.endswith("/"):
        return False
    for segment in raw_path.split("/"):
        if segment in (".", ".."):
            return False
        index = segment.find("%")
        while index != -1:
            escaped = unquote(segment[index : index + 3])
            if escaped == "/" or (escaped.isascii() and (escaped.isalnum() or escaped in "-._~")):
                return False
            index = segment.find("%", index + 1)
    return True


def _sort_key(value: Any) -> tuple[int, float, str]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (1, float(value), "")
    if isinstance(value, str):
        return (2, 0.0, value.casefold())
    return (0, 0.0, "")


@dataclass(slots=True)
class RecordedRequest:
    """One request the fake received, as it arrived."""

    method: str
    #: Path below the API prefix, percent-decoded, such as ``/admin/sessions``.
    path: str
    #: Path as it was sent, with any sub-path, the API prefix and its escapes.
    raw_path: str
    #: Query parameters; where one repeats this holds its first value.
    query: dict[str, str]
    #: Every query parameter in the order sent, repeats included.
    query_items: list[tuple[str, str]]
    #: Request headers. Lookups ignore case.
    headers: Mapping[str, str]
    #: Decoded JSON body, ``None`` when there was none or it was not JSON.
    body: Any
    #: Body as text.
    text: str
    #: Status the fake answered with; ``None`` when it dropped the connection.
    status: int | None = None

    @property
    def bearer(self) -> str | None:
        """The API key the request carried, without the ``Bearer`` word."""
        scheme, _, secret = self.headers.get("Authorization", "").partition(" ")
        return secret.strip() if scheme.lower() == "bearer" and secret.strip() else None

    @property
    def profile_id(self) -> str | None:
        """The ``X-Profile-Id`` header, ``None`` when it was not sent."""
        return self.headers.get("X-Profile-Id")

    def __repr__(self) -> str:
        """Keep assertion messages short."""
        query = "&".join(f"{name}={value}" for name, value in self.query_items)
        return f"<{self.method} {self.path}{'?' if query else ''}{query} -> {self.status}>"


@dataclass(slots=True)
class FakeKey:
    """An API key the fake accepts."""

    secret: str
    key_id: str
    user_id: str
    #: Empty for an unscoped key.
    scopes: tuple[str, ...] = ()
    #: Set for a profile key, which always acts as this profile.
    profile_id: str | None = None
    label: str = ""
    rate_tier: str = "standard"
    created_at: str = field(default_factory=timestamp)
    #: Advances when the key is edited.
    revision: int = 1

    @property
    def etag(self) -> str:
        """The validator ``If-Match`` is compared with."""
        return f'"key-{self.key_id}-{self.revision}"'


@dataclass(slots=True)
class Fault:
    """A way a path misbehaves. Returned by the fault methods of ``FakeSilo``."""

    kind: str
    pattern: str
    method: str | None
    #: How many more requests it applies to; ``None`` means every one.
    remaining: int | None
    #: Whether the operation runs first, so its effects happen.
    after: bool = False
    problem: _Problem | None = None
    answer: Callable[[], web.Response] | None = None
    #: How many requests it has applied to.
    hits: int = 0

    def matches(self, record: RecordedRequest, *, after: bool) -> bool:
        """Whether this fault applies to a request at this point of its handling."""
        if self.after is not after or self.remaining == 0:
            return False
        if self.method is not None and self.method != record.method:
            return False
        return fnmatchcase(record.path, self.pattern)


@dataclass(slots=True)
class _Grant:
    """What an events ticket stands for."""

    key: FakeKey
    role: str
    profile_id: str | None


@dataclass(slots=True)
class _Ledger:
    """Command identities one playback session has seen."""

    latest: int = 0
    receipts: dict[str, tuple[str, dict[str, Any]]] = field(default_factory=dict)


@dataclass(slots=True)
class _Call:
    """One admitted request on its way to a handler."""

    request: web.Request
    record: RecordedRequest
    params: dict[str, str]
    key: FakeKey | None = None
    user: dict[str, Any] | None = None
    profile: dict[str, Any] | None = None
    body: dict[str, Any] = field(default_factory=dict)

    @property
    def scoped(self) -> bool:
        """Whether a scoped key made the request."""
        return self.key is not None and bool(self.key.scopes)

    def flag(self, name: str) -> bool:
        """Read a boolean query parameter; only ``true`` and ``false`` are booleans."""
        value = self.request.query.get(name)
        if value is None:
            return False
        if value not in ("true", "false"):
            raise _invalid(f"query.{name}", "invalid_type", "expected true or false")
        return value == "true"

    def number(self, name: str, default: int, low: int, high: int) -> int:
        """Read an integer query parameter within its declared bounds."""
        value = self.request.query.get(name)
        if value is None:
            return default
        if not value.isascii() or not value.isdecimal() or not low <= int(value) <= high:
            raise _invalid(f"query.{name}", "out_of_range", f"expected {low} to {high}")
        return int(value)


@dataclass(frozen=True, slots=True)
class _Operation:
    """One operation of the API and who may call it."""

    method: str
    segments: tuple[str, ...]
    handler: Callable[[FakeSilo, _Call], Any]
    #: ``public``, ``account`` (any valid key) or ``admin`` (an administrator's key).
    access: str
    #: Scopes that admit a scoped key. Empty: no scoped key may call it.
    scopes: frozenset[str]
    #: What ``X-Profile-Id`` means here: ``ignored``, ``optional`` or ``required``.
    profile: str
    query: frozenset[str]
    #: Whether a JSON body is read: ``none``, ``optional`` or ``required``.
    body: str

    def match(self, method: str, segments: list[str]) -> dict[str, str] | None:
        """Return the path parameters when the request is this operation."""
        if method != self.method:
            return None
        params: dict[str, str] = {}
        for index, wanted in enumerate(self.segments):
            if wanted.endswith("+}"):
                rest = segments[index:]
                if not rest or not all(rest):
                    return None
                params[wanted[1:-2]] = "/".join(unquote(part) for part in rest)
                return params
            if index >= len(segments):
                return None
            if wanted.startswith("{"):
                if not segments[index]:
                    return None
                params[wanted[1:-1]] = unquote(segments[index])
            elif wanted != segments[index]:
                return None
        return params if len(segments) == len(self.segments) else None


_OPERATIONS: list[_Operation] = []


def _operation(
    method: str,
    path: str,
    *,
    access: str = "account",
    scopes: Iterable[str] = (),
    profile: str = "ignored",
    query: Iterable[str] = (),
    body: str = "none",
) -> Callable[[Callable[[FakeSilo, _Call], Any]], Callable[[FakeSilo, _Call], Any]]:
    """Register a handler as one operation of the API."""

    def register(handler: Callable[[FakeSilo, _Call], Any]) -> Callable[[FakeSilo, _Call], Any]:
        _OPERATIONS.append(
            _Operation(
                method,
                tuple(path.strip("/").split("/")),
                handler,
                access,
                frozenset(scopes),
                profile,
                frozenset(query),
                body,
            )
        )
        return handler

    return register


def _check_body(
    body: Mapping[str, Any],
    *,
    required: Mapping[str, Callable[[Any], bool]] | None = None,
    optional: Mapping[str, Callable[[Any], bool]] | None = None,
) -> None:
    """Refuse a body with a missing, unknown or malformed member."""
    required = required or {}
    known = {**required, **(optional or {})}
    for name in required:
        if name not in body:
            raise _invalid(f"body.{name}", "required", f"expected required property {name}")
    for name, value in body.items():
        if name not in known:
            raise _invalid(f"body.{name}", "unknown_property", "unexpected property")
        if not known[name](value):
            raise _invalid(f"body.{name}", "invalid_value", "the value is not acceptable")


def _request_view(row: Mapping[str, Any]) -> str:
    """The view of the request list that holds a request."""
    if row["outcome"] == "failed":
        return "failed"
    if row["outcome"] != "active" or row["status"] == "completed":
        return "done"
    return "needs_approval" if row["status"] == "pending" else "in_progress"


def _text(low: int = 0, high: int | None = None) -> Callable[[Any], bool]:
    def check(value: Any) -> bool:
        return isinstance(value, str) and len(value) >= low and (high is None or len(value) <= high)

    return check


def _integer(low: int, high: int) -> Callable[[Any], bool]:
    def check(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high

    return check


def _is_uuid(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _is_scope_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(scope, str) for scope in value)


class FakeSocket:
    """One events socket the fake accepted, for a test to drive."""

    def __init__(
        self,
        silo: FakeSilo,
        request: web.Request,
        socket: web.WebSocketResponse,
        grant: _Grant,
        *,
        ticket: str,
        offered: tuple[str, ...],
        declared: tuple[str, ...],
    ) -> None:
        """Wrap an upgraded connection."""
        self._silo = silo
        self._request = request
        self._socket = socket
        self._done = asyncio.Event()
        #: The ticket the handshake presented.
        self.ticket = ticket
        #: The key that minted the ticket.
        self.key = grant.key
        #: ``monitor`` or ``user``.
        self.role = grant.role
        #: Profile the ticket was minted for, if any.
        self.profile_id = grant.profile_id
        #: Subprotocols the client offered, in order.
        self.offered = offered
        #: Subprotocol the fake selected; ``None`` when it selected none.
        self.selected = socket.ws_protocol
        #: Channels named in the URL.
        self.declared = declared
        #: Channels this connection may subscribe to.
        self.available = self._available(grant)
        #: Channels the fake accepted.
        self.subscribed: tuple[str, ...] = ()
        #: Text frames the client sent, decoded where they were JSON.
        self.received: list[Any] = []
        #: Code this side closed with; ``None`` while open or when the client left.
        self.close_code: int | None = None

    @staticmethod
    def _available(grant: _Grant) -> tuple[str, ...]:
        if grant.role == "monitor":
            return MONITOR_CHANNELS
        return tuple(
            channel for scope, channel in EVENT_SCOPE_CHANNELS.items() if scope in grant.key.scopes
        )

    @property
    def closed(self) -> bool:
        """Whether the connection has ended."""
        return self._done.is_set()

    async def send(self, frame: Mapping[str, Any] | str | bytes) -> None:
        """Send one frame: a mapping as JSON text, text and bytes as they are."""
        if isinstance(frame, bytes):
            await self._socket.send_bytes(frame)
        elif isinstance(frame, str):
            await self._socket.send_str(frame)
        else:
            await self._socket.send_json(frame)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        """Close from the server side with a close code, and wait for the end."""
        if not self._socket.closed:
            self.close_code = code
            await self._socket.close(code=code, message=reason.encode())
        await self._done.wait()

    async def access_changed(self) -> None:
        """Tell the client its access changed: the frame, then close 4001."""
        await self.send({"type": "access_changed"})
        await self.close(CLOSE_ACCESS_CHANGED, "access_changed")

    async def drop(self) -> None:
        """Cut the connection without a close frame, as a server that went away."""
        transport = self._request.transport
        if transport is not None:
            transport.abort()
        await self._done.wait()

    async def wait_closed(self, within: float = 5.0) -> None:
        """Wait until the connection has ended, whoever ended it."""
        async with asyncio.timeout(within):
            await self._done.wait()

    async def _greet(self) -> None:
        hello: dict[str, Any] = {"type": "hello"}
        if self._silo.hello_lists_channels:
            hello["available_channels"] = list(self.available)
        waits = self._silo.subscribe_frame_required or not self.declared
        if waits:
            hello["required_action"] = "subscribe"
        await self._socket.send_json(hello)
        if not waits:
            await self._subscribe(self.declared)

    async def _subscribe(self, requested: Iterable[str]) -> None:
        requested = tuple(dict.fromkeys(requested))
        self.subscribed = tuple(channel for channel in requested if channel in self.available)
        rejected = [
            {"channel": channel, "code": self._rejection(channel)}
            for channel in requested
            if channel not in self.available
        ]
        await self._socket.send_json(
            {"type": "subscribed", "channels": list(self.subscribed), "rejected": rejected}
        )
        for channel in self.subscribed:
            if channel in self._silo.snapshots:
                await self._socket.send_json(
                    {"type": "snapshot", "channel": channel, "data": self._silo.snapshots[channel]}
                )
        self._silo._pulse()

    def _rejection(self, channel: str) -> str:
        # The documentation names profile_required for a profile-less user
        # connection; "forbidden" for the rest is this fake's word.
        if channel == "notifications" and self.role == "user" and self.profile_id is None:
            return "profile_required"
        return "forbidden"

    async def _run(self) -> None:
        """Serve the connection until either side ends it."""
        try:
            await self._greet()
            self._silo.sockets.append(self)
            self._silo._pulse()
            async for message in self._socket:
                if message.type is not WSMsgType.TEXT:
                    continue
                try:
                    frame = json.loads(message.data)
                except ValueError:
                    frame = message.data
                self.received.append(frame)
                self._silo._pulse()
                channels = frame.get("channels") if isinstance(frame, dict) else None
                if (
                    isinstance(frame, dict)
                    and frame.get("type") == "subscribe"
                    and isinstance(channels, list)
                    and all(isinstance(channel, str) for channel in channels)
                ):
                    await self._subscribe(channels)
                else:
                    # A malformed frame is a policy violation.
                    self.close_code = CLOSE_POLICY_VIOLATION
                    await self._socket.close(code=CLOSE_POLICY_VIOLATION, message=b"bad frame")
        except ConnectionError:
            # The client left in the middle of a write.
            pass
        finally:
            self._done.set()
            self._silo._pulse()


class FakeSilo:
    """A Silo server that lives in memory and listens on 127.0.0.1.

    Start it with ``await silo.start()`` (or ``async with``) and point a client
    at ``silo.url``. A new fake has one administrator account, the owner, with
    one profile, and no keys. The collections below are public: read and
    change them, or use the ``add_*`` methods, which fill in the members the
    contract requires.

    Switches, all of them off in a new fake:

    ``key_budget``
        Requests one key may send in a burst; ``None`` counts nothing. Each key
        has its own bucket, refilled with ``key_rate`` requests a second (20,
        the server's default for both). A request over the budget gets 429 with
        ``Retry-After`` before anything else is checked but the key itself.
        ``clock`` is the bucket's time source, for tests that do not sleep.
    ``redirect_to``
        A base URL. Every request is then answered with ``redirect_status``
        (308) and the same path and query below that URL, whoever sends it.
    ``keys_skip_pin``
        On, as in the contract. False asks for a proof of PIN-locked profiles.
    ``playback_control``
        On. False makes every well-formed session command answer 503.
    ``max_page_size``
        Rows per page at most, whatever ``limit`` says.
    ``subscribe_frame_required``, ``hello_lists_channels``, ``socket_protocol``
        How the events socket greets.

    Per route, ``fail()``, ``rate_limit()``, ``respond()``, ``stall()`` and
    ``drop()`` make matching requests misbehave, always or a number of times.

    What a key may do is not a switch: ``add_key(scopes=...)`` makes a scoped
    key, and a route its scopes do not admit answers 403 before the query or
    the body is looked at. ``admin:monitor:read`` alone reads the sessions but
    is refused every command; ``admin:sessions:summary:read`` alone reads the
    session capability document but not ``GET /admin/sessions``.
    """

    def __init__(self, *, base_path: str = "", server_version: str = "1.0.0-fake") -> None:
        """Create a server. ``base_path`` mounts it under a reverse-proxy sub-path."""
        self.base_path = base_path.rstrip("/")
        self._server: TestServer | None = None
        self._activity = asyncio.Event()
        self._released = asyncio.Event()
        self._faults: list[Fault] = []
        self._ids = itertools.count(1)
        self._tickets: dict[str, _Grant] = {}
        self._ledgers: dict[str, _Ledger] = {}
        self._terminated: set[str] = set()
        self._buckets: dict[str, tuple[float, float]] = {}
        self._artwork: dict[str, tuple[bytes, str | None, str]] = {}

        #: Every request received, oldest first.
        self.requests: list[RecordedRequest] = []
        #: Errors raised inside the fake itself. A test should find none.
        self.crashes: list[BaseException] = []

        #: ``GET /system/info``.
        self.system_info: dict[str, Any] = {
            "api_major": 2,
            "contract_digest": "sha256:" + "5f" * 32,
            "links": {
                "capabilities": f"{API_PREFIX}/system/capabilities",
                "identity": f"{API_PREFIX}/system/identity",
                "openapi": f"{API_PREFIX}/openapi.json",
            },
            "server_version": server_version,
        }
        #: ``GET /system/identity``.
        self.identity: dict[str, Any] = {"server_id": "silo-fake-7d1c2b"}
        #: ``GET /admin/sessions/capabilities``. ``allowed`` is added per caller.
        self.session_features: dict[str, Any] = {
            "state": "available",
            "available": True,
            "revision": "sessions-1",
            "lifecycle_events": True,
            "device_identity": True,
            "effective_play_method": True,
            "effective_play_method_values": ["direct", "remux", "direct_stream", "transcode"],
            "egress": False,
            "is_jellyfin_client": True,
            "stream_location": True,
            "subtitle": True,
            "summary": True,
            "user_filter": True,
            "tone_map_mode": True,
            "tone_map_mode_values": [],
            "transcode_hw_accel": True,
            "adaptation_reasons": False,
            "adaptation_reason_values": [],
            "client_build": False,
            "client_channel": False,
            "network_access_route": False,
            "node_observations": False,
            "node_routing": False,
            "output_format": False,
            "source_video_height": False,
            "target_audio_channels": False,
        }
        #: ``GET /admin/sessions/command-capabilities``. ``allowed`` is added per
        #: caller, and is true for every caller the read admits: the contract
        #: does not say that a key without the control scope is told otherwise.
        self.command_features: dict[str, Any] = {
            "state": "available",
            "available": True,
            "revision": "commands-1",
            "actions": ["pause", "resume", "stop", "message", "terminate"],
            "sequenced_commands": True,
            "terminate_revokes_authority": True,
        }
        #: ``GET /events/capabilities``. ``allowed`` is added per caller.
        self.events_features: dict[str, Any] = {
            "state": "available",
            "revision": "events-1",
            "schema_version": 2,
            "subscribe_frame": True,
            "declared_channels": True,
            "subscribe_grace_period_seconds": 10,
            "max_requested_channels": 16,
            "channels": [*MONITOR_CHANNELS, "user_state", "user_settings", "notifications"],
        }
        #: ``GET /scan/capabilities``. ``allowed`` is added per caller.
        self.scan_features: dict[str, Any] = {"state": "available", "revision": "scan-1"}
        #: ``GET /admin/server/status``.
        self.server_status: dict[str, Any] = {
            "artwork_storage": {"locked": False, "private_locked": False, "status_known": True},
            "health": {
                "errors_24h": 0,
                "warnings_24h": 2,
                "postgres": {"configured": True, "ok": True, "latency_ms": 1.4},
                "redis": {"configured": True, "ok": True, "latency_ms": 0.6},
            },
            "restart_mark_count": 0,
            "restart_requested": False,
            "restart_required": False,
            "started_at": "2026-12-01T06:00:00.000Z",
        }
        #: ``GET /admin/system/resources``. A scoped key does not see a disk's ``path``.
        self.resources: dict[str, Any] = {
            "available": True,
            "stale": False,
            "sampled_at": "2026-12-20T18:30:00.000Z",
            "gpu": [],
            "system": {
                "cores": 8,
                "cpu_pct": 17,
                "load1": 0.42,
                "mem_total_mb": 16000,
                "mem_used_mb": 6200,
                "net_rx_bps": 120000,
                "net_tx_bps": 4800000,
                "disks": [
                    {"path": "/srv/media", "role": "media", "total_gb": 8000.0, "used_gb": 5100.5}
                ],
            },
        }
        #: ``GET /admin/requests/counts``.
        self.request_counts: dict[str, Any] = {
            "done": 12,
            "failed": 1,
            "in_progress": 2,
            "needs_approval": 3,
            "requests_enabled": True,
        }
        #: Media requests by id, shaped like ``GET /admin/requests`` items. While
        #: there is one, the counters above are counted from these instead;
        #: ``requests_enabled`` always comes from ``request_counts``.
        self.media_requests: dict[str, dict[str, Any]] = {}
        #: ``GET /admin/issues/counts``.
        self.issue_counts: dict[str, Any] = {
            "dismissed": 1,
            "enabled": True,
            "open": 2,
            "resolved": 7,
        }
        #: ``GET /admin/backups``, without the two members for a running backup.
        self.backups: dict[str, Any] = {
            "busy": False,
            "destination": "local",
            "destination_available": True,
            "enabled": True,
            "encrypted": False,
            "items": [],
            "keep": 7,
            "key_check": "",
            "key_confirmed": True,
            "last_run": {
                "id": "20261220T030000Z-nightly",
                "kind": "nightly",
                "status": "complete",
                "started_at": "2026-12-20T03:00:00.000Z",
                "finished_at": "2026-12-20T03:04:00.000Z",
            },
            "last_success_at": "2026-12-20T03:04:00.000Z",
            "other_server_ids": [],
            "server_id": "silo-fake-7d1c2b",
            "warnings": [],
        }
        #: ``GET /admin/insights/capabilities``. ``allowed`` is added per caller.
        self.insights_features: dict[str, Any] = {
            "state": "available",
            "available": True,
            "revision": "insights-1",
            "breakdowns": True,
            "library": True,
            "titles": True,
            "node_egress_daily": False,
            "profile_filter": True,
        }
        #: Finished viewings, one row for each: ``day``, ``user_id``,
        #: ``profile_id``, ``watch_seconds``, ``plays``. See ``add_viewing()``.
        self.viewings: list[dict[str, Any]] = []
        #: Rows of ``GET /calendar``. ``followed_by`` is the fake's own note: the
        #: ids of the profiles that follow the title, ``None`` for everybody.
        self.releases: list[dict[str, Any]] = []
        #: ``GET /admin/stats``.
        self.stats: dict[str, Any] = {
            "active_streams": 0,
            "advisory_titles": 0,
            "total_files": 5120,
            "total_items": 4980,
            "total_movie_files": 820,
            "total_movies": 800,
            "total_show_files": 4300,
            "total_shows": 96,
            "total_storage_bytes": 5476083302400,
            "total_users": 1,
            "watch_providers": [],
        }

        #: Login accounts by id, shaped like ``GET /admin/users`` rows.
        self.users: dict[str, dict[str, Any]] = {}
        #: Household profiles of each account, shaped like ``GET /profiles`` rows.
        self.profiles: dict[str, list[dict[str, Any]]] = {}
        #: API keys by secret.
        self.keys: dict[str, FakeKey] = {}
        #: ``GET /admin/devices`` rows.
        self.devices: list[dict[str, Any]] = []
        #: Live playback sessions by id, shaped like ``GET /admin/sessions`` rows.
        self.sessions: dict[str, dict[str, Any]] = {}
        #: ``GET /libraries`` rows.
        self.libraries: list[dict[str, Any]] = []
        #: Catalog items by content id, shaped like ``GET /catalog`` items.
        self.items: dict[str, dict[str, Any]] = {}
        #: Ids of the libraries that hold each item, by content id. An item
        #: that no enabled library holds is missing from the administrator listing.
        self.item_libraries: dict[str, set[str]] = {}
        #: ``GET /admin/playback-history/{session_id}`` entries by session id.
        self.history: dict[str, dict[str, Any]] = {}
        #: ``GET /home/sections`` rows.
        self.home: list[dict[str, Any]] = []
        #: Rows of a library's page by library id, shaped like the Home rows.
        self.library_pages: dict[str, list[dict[str, Any]]] = {}
        #: ``GET /catalog/series/{id}/seasons`` rows by series id.
        self.seasons: dict[str, list[dict[str, Any]]] = {}
        #: Episode rows by series id and season number.
        self.episodes: dict[tuple[str, int], list[dict[str, Any]]] = {}
        #: ``GET /images/capabilities``. ``allowed`` is added per caller.
        self.image_features: dict[str, Any] = {
            "state": "available",
            "revision": "images-1",
            "param": "image_size",
            "sizes": ["small", "medium", "large", "original"],
            "slot_width_params": {
                "poster": "poster_width",
                "backdrop": "backdrop_width",
                "logo": "logo_width",
                "still": "still_width",
                "photo": "photo_width",
            },
            "episode_parent_artwork": True,
            "episode_still_provenance": True,
        }
        #: ``GET /catalog/search/capabilities``. ``allowed`` is added per caller.
        self.search_features: dict[str, Any] = {
            "state": "available",
            "revision": "search-1",
            "provider": "postgres",
            "video_with_episodes_scope": True,
        }
        #: Library jobs by id.
        self.jobs: dict[str, dict[str, Any]] = {}
        #: ``(user id, profile id, content id)`` of everything marked watched.
        self.watched: set[tuple[str, str, str]] = set()
        #: ``(user id, profile id, content id)`` of every favorite.
        self.favorites: set[tuple[str, str, str]] = set()
        #: Session commands that were applied, oldest first, terminates included.
        self.commands: list[dict[str, Any]] = []
        #: Bodies of the scans that were accepted.
        self.scans: list[dict[str, Any]] = []

        #: The contract lets an account key act as a PIN-protected profile
        #: without proof. Set this to False for a server that answers such a
        #: request with 403 ``profile_verification_required`` instead.
        self.keys_skip_pin = True
        #: Whether the server can reach players. Without it commands answer 503.
        self.playback_control = True
        #: Serve at most this many rows per page, whatever ``limit`` asks for,
        #: so paging can be tested with a handful of rows.
        self.max_page_size: int | None = None
        #: Requests a key may send at once, ``None`` for no limit.
        self.key_budget: int | None = None
        #: Requests a second that flow back into a key's budget.
        self.key_rate: float = 20.0
        #: Seconds on the clock the budget is measured with.
        self.clock: Callable[[], float] = time.monotonic
        #: Base URL every request is redirected to, ``None`` to serve it here.
        self.redirect_to: str | None = None
        self.redirect_status = 308

        #: Events sockets the fake accepted and greeted, oldest first.
        self.sockets: list[FakeSocket] = []
        #: Subprotocol the server selects. ``{ticket}`` stands for the presented
        #: ticket; ``None`` selects none.
        self.socket_protocol: str | None = EVENTS_PROTOCOL
        #: Whether the greeting asks for a ``subscribe`` frame even when the URL
        #: declares channels. Without declared channels it always does.
        self.subscribe_frame_required = False
        #: Whether ``hello`` carries ``available_channels``.
        self.hello_lists_channels = True
        #: Snapshot ``data`` sent for a channel right after it is subscribed.
        #: A channel that is not listed gets no snapshot frame.
        self.snapshots: dict[str, Any] = {"sessions": None, "downloads": None}

        #: The owner: an administrator account every server has.
        self.owner = self.add_user("marta", role="admin", is_owner=True, profiles=("Marta",))

    # ------------------------------------------------------------- lifecycle

    async def start(self) -> Self:
        """Start listening on a free port of 127.0.0.1."""
        if self._server is None:
            app = web.Application()
            app.router.add_route("*", "/{tail:.*}", self._dispatch)
            self._server = TestServer(app)
            # A short shutdown wait keeps a forgotten open request from
            # holding a test for a minute.
            await self._server.start_server(access_log=None, shutdown_timeout=1.0)
        return self

    async def close(self) -> None:
        """Release stalled requests, close every socket and stop listening."""
        self._released.set()
        for socket in list(self.sockets):
            with contextlib.suppress(ConnectionError, RuntimeError):
                await socket.close(1001, "going away")
        if self._server is not None:
            await self._server.close()
            self._server = None

    async def __aenter__(self) -> Self:
        """Start the server."""
        return await self.start()

    async def __aexit__(self, *details: object) -> None:
        """Stop the server."""
        await self.close()

    @property
    def url(self) -> str:
        """Base URL to give a client, with the sub-path when there is one."""
        if self._server is None:
            raise RuntimeError("the fake Silo server is not started")
        return f"http://127.0.0.1:{self._server.port}{self.base_path}"

    # ----------------------------------------------------------------- state

    def add_user(
        self,
        username: str,
        *,
        role: str = "user",
        user_id: str | None = None,
        email: str | None = None,
        is_owner: bool = False,
        profiles: Iterable[str] = (),
        **fields: Any,
    ) -> dict[str, Any]:
        """Add a login account, with a profile for each name in ``profiles``."""
        user_id = user_id or str(next(self._ids))
        now = timestamp()
        user: dict[str, Any] = {
            "id": user_id,
            "username": username,
            "email": email or f"{username}@silo.test",
            "enabled": True,
            "role": role,
            "is_owner": is_owner,
            "permissions": [],
            "created_at": now,
            "updated_at": now,
            "last_active_at": None,
            "password_login": True,
            "password_change_required": False,
            "break_glass": False,
            "access_group_id": None,
            "library_ids": None,
            "max_playback_quality": None,
            "max_streams": None,
            "max_transcodes": None,
            "max_profiles": None,
            "max_local_stream_bitrate_kbps": None,
            "max_remote_stream_bitrate_kbps": None,
            "transcode_allowed": None,
            "audio_transcode_allowed": None,
            "download_allowed": None,
            "download_transcode_allowed": None,
            "requests_allowed": None,
            "effective_policy": {
                "library_ids": None,
                "max_playback_quality": "",
                "max_streams": 0,
                "max_transcodes": 0,
                "max_profiles": 5,
                "max_local_stream_bitrate_kbps": 0,
                "max_remote_stream_bitrate_kbps": 0,
                "transcode_allowed": True,
                "audio_transcode_allowed": True,
                "download_allowed": True,
                "download_transcode_allowed": True,
                "requests_allowed": True,
                "permissions": [],
            },
        }
        user.update(fields)
        self.users[user_id] = user
        self.profiles[user_id] = []
        for name in profiles:
            self.add_profile(name, user=user)
        return user

    def add_profile(
        self,
        name: str,
        *,
        user: Mapping[str, Any] | None = None,
        profile_id: str | None = None,
        has_pin: bool = False,
        is_primary: bool | None = None,
        is_child: bool = False,
        **fields: Any,
    ) -> dict[str, Any]:
        """Add a household profile to an account (the owner's by default).

        The first profile of an account is its primary one unless told otherwise.
        """
        user = user or self.owner
        siblings = self.profiles[user["id"]]
        now = timestamp()
        profile: dict[str, Any] = {
            "id": profile_id or f"profile-{next(self._ids):04d}",
            "name": name,
            "has_pin": has_pin,
            "is_primary": not siblings if is_primary is None else is_primary,
            "is_child": is_child,
            "avatar": "",
            "avatar_source": "none",
            "language": "",
            "preferred_metadata_language": "",
            "subtitle_language": "",
            "subtitle_mode": "",
            "show_forced_subtitles": True,
            "quality_preference": "",
            "max_playback_quality": "",
            "max_content_rating": "",
            "max_advisory_age": None,
            "require_advisory_age": False,
            "requests_allowed": True,
            "library_restrictions_enabled": False,
            "allowed_library_ids": [],
            "auto_play_next_preview": True,
            "auto_skip_intro": False,
            "auto_skip_credits": False,
            "auto_skip_recap": False,
            "created_at": now,
            "updated_at": now,
        }
        profile.update(fields)
        siblings.append(profile)
        return profile

    def add_key(
        self,
        *,
        user: Mapping[str, Any] | None = None,
        scopes: Iterable[str] = (),
        profile: Mapping[str, Any] | str | None = None,
        label: str = "test key",
        secret: str | None = None,
    ) -> str:
        """Add an API key and return its secret.

        Without arguments this is an unscoped key of the owner, which is an
        administrator key. ``scopes`` makes it a scoped key and ``profile``
        binds it to one profile.
        """
        key_id = str(next(self._ids))
        secret = secret or f"sa_fake_{key_id}_{secrets.token_hex(6)}"
        profile_id = profile if isinstance(profile, str) or profile is None else profile["id"]
        self.keys[secret] = FakeKey(
            secret=secret,
            key_id=key_id,
            user_id=(user or self.owner)["id"],
            scopes=tuple(scopes),
            profile_id=profile_id,
            label=label,
        )
        return secret

    def add_request(
        self,
        title: str = "Granite Tide",
        *,
        status: str = "pending",
        outcome: str = "active",
        media_type: str = "movie",
        user: Mapping[str, Any] | None = None,
        request_id: str | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        """Add a media request, made by the first profile of an account.

        Change the row to move the request on, as the server would.
        """
        user = user or self.owner
        number = next(self._ids)
        # One second apart, so that the order of the list is certain.
        made = timestamp(datetime(2026, 12, 20, 12, tzinfo=UTC) + timedelta(seconds=number))
        row: dict[str, Any] = {
            "id": request_id or str(number),
            "title": title,
            "year": 2024,
            "media_type": media_type,
            "status": status,
            "outcome": outcome,
            "seasons": [],
            "season_progress": [],
            "targets": [],
            "provider": "tmdb",
            "source": "request",
            "tmdb_id": str(900000 + number),
            "is_anime": False,
            "created_at": made,
            "updated_at": made,
            "requested_by_user_id": user["id"],
            "requested_by_profile_id": self.profiles[user["id"]][0]["id"],
            "poster_url": f"/api/v2/artwork/requests/{number}",
        }
        row.update(fields)
        self.media_requests[row["id"]] = row
        return row

    async def revoke_key(self, secret: str) -> None:
        """Delete a key and close its events sockets with 4002."""
        self.keys.pop(secret, None)
        self._tickets = {
            ticket: grant for ticket, grant in self._tickets.items() if grant.key.secret != secret
        }
        for socket in self.open_sockets:
            if socket.key.secret == secret:
                await socket.close(CLOSE_CREDENTIAL_INVALID, "credential_invalid")

    def add_device(
        self,
        name: str = "Living room TV",
        *,
        user: Mapping[str, Any] | None = None,
        platform: str = "tvos",
        device_id: str | None = None,
        profiles: Iterable[Mapping[str, Any]] = (),
        **fields: Any,
    ) -> dict[str, Any]:
        """Add a registered device of an account (the owner's by default)."""
        user = user or self.owner
        used_by = [
            {
                "profile_id": profile["id"],
                "profile_name": profile["name"],
                "override_count": 0,
                "last_updated": None,
            }
            for profile in profiles
        ]
        device: dict[str, Any] = {
            "device_id": device_id or f"device-{next(self._ids):04d}",
            "device_name": name,
            "device_platform": platform,
            "user_id": user["id"],
            "username": user["username"],
            "email": user["email"],
            "last_updated": None,
            "override_count": 0,
            "profile_count": len(used_by),
            "profiles": used_by,
        }
        device.update(fields)
        self.devices.append(device)
        return device

    def add_session(
        self,
        *,
        user: Mapping[str, Any] | None = None,
        profile: Mapping[str, Any] | None = None,
        session_id: str | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        """Add a live playback session and return its row.

        It plays for the owner's first profile unless ``user`` or ``profile``
        say otherwise. ``fields`` overrides any member of the row.
        """
        user = user or self.owner
        if profile is None:
            profile = next(iter(self.profiles.get(user["id"], [])), None)
        number = next(self._ids)
        now = timestamp()
        session: dict[str, Any] = {
            "session_id": session_id or f"session-{number:04d}",
            "user_id": user["id"],
            "username": user["username"],
            "profile_id": profile["id"] if profile else "",
            "media_file_id": str(70000 + number),
            "requested_media_file_id": str(70000 + number),
            "media_title": "Granite Tide",
            "media_type": "movie",
            "play_method": "direct",
            "effective_play_method": "direct",
            "reporting_node": "main",
            "file_duration": 5400,
            "position_seconds": 0.0,
            "started_at": now,
            "updated_at": now,
            "is_paused": False,
            "has_playback_control": True,
            "stream_location": "local",
            "audio_track_index": 0,
            "transcode_audio": False,
            "stream_bitrate_kbps": None,
            "target_bitrate_kbps": None,
            "source_bitrate_kbps": None,
            "source_audio_channels": None,
            "subtitle": None,
            "lifecycle_seq": number,
        }
        if profile:
            session["profile_name"] = profile["name"]
        session.update(fields)
        self.sessions[session["session_id"]] = session
        return session

    def end_session(self, session_id: str) -> dict[str, Any] | None:
        """Remove a session as if its player stopped. Returns the row.

        No history entry appears by itself: ``add_history()`` writes it, so a
        test decides whether and when the server knows how the session ended.
        """
        return self.sessions.pop(session_id, None)

    def add_history(
        self, session: Mapping[str, Any] | str, *, end_reason: str | None = "stopped", **fields: Any
    ) -> dict[str, Any]:
        """Record how a playback ended and return the entry.

        ``session`` is the session's row, or only its id. ``end_reason`` is one
        of ``stopped``, ``terminated``, ``expired``, ``aborted`` and
        ``replaced``, or ``None`` where the server does not know.
        """
        row: Mapping[str, Any] = {"session_id": session} if isinstance(session, str) else session
        entry: dict[str, Any] = {
            "user_id": self.owner["id"],
            "username": self.owner["username"],
            "profile_id": "",
            "profile_name": row.get("profile_name") or "",
            "media_file_id": "70000",
            "media_item_id": row.get("media_item_id") or "",
            "media_type": "movie",
            "media_title": "Granite Tide",
            "series_title": row.get("series_title") or "",
            "play_method": "direct",
            "started_at": timestamp(),
            **{name: row[name] for name in _HISTORY_MEMBERS if name in row},
            **dict.fromkeys(_HISTORY_NULLS),
            "adaptation_reasons": [],
            "completed": False,
            "duration_seconds": row.get("file_duration"),
            "end_position_seconds": row.get("position_seconds", 0.0),
            "end_reason": end_reason,
            "ended_at": timestamp(),
            "is_jellyfin_client": False,
            "lifecycle_seq": next(self._ids),
            "measured": False,
            "route_facts_recorded": False,
        }
        entry.update(fields)
        self.history[entry["session_id"]] = entry
        return entry

    def add_library(
        self,
        name: str,
        *,
        kind: str = "movies",
        library_id: str | None = None,
        enabled: bool = True,
        **fields: Any,
    ) -> dict[str, Any]:
        """Add a library. A disabled one is hidden from ``GET /user/libraries``."""
        library_id = library_id or str(next(self._ids))
        library: dict[str, Any] = {
            "id": library_id,
            "name": name,
            "type": kind,
            "enabled": enabled,
            "paths": [f"/srv/media/{name.lower().replace(' ', '-')}"],
            "sort_order": len(self.libraries),
            "metadata_language": "",
            "episode_order_provider": "",
            "trailer_kinds": [],
            "auto_translate_metadata": False,
            "box_set_min_movies": 2,
            "box_sets_enabled": False,
            "box_sets_in_search": False,
            "chapter_thumbnails_enabled": False,
            "chapter_thumbnails_supported": False,
            "intro_detection_enabled": False,
            "realtime_monitoring": False,
            "trickplay_enabled": False,
            "trickplay_supported": False,
        }
        library.update(fields)
        self.libraries.append(library)
        return library

    def add_item(
        self,
        title: str,
        *,
        kind: str = "movie",
        library: Mapping[str, Any] | str | None = None,
        content_id: str | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        """Add a catalog item. Items added later have a later ``added_at``.

        ``library`` puts it into one library; ``put_in_library()`` adds more.
        """
        number = next(self._ids)
        added = datetime(2026, 11, 1, 12, tzinfo=UTC) + timedelta(minutes=number)
        item: dict[str, Any] = {
            "content_id": content_id or f"{kind}-fake-{number:04d}",
            "title": title,
            "type": kind,
            "status": "matched",
            "genres": [],
            "keywords": [],
            "added_at": timestamp(added),
        }
        item.update(fields)
        self.items[item["content_id"]] = item
        if library is not None:
            self.put_in_library(item, library)
        return item

    def add_marked_item(
        self,
        title: str,
        *,
        credits_start: float | None = None,
        versions: Mapping[str, float | None] | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        """Add a catalog item with markers.

        ``credits_start`` is the title's own marker. ``versions`` holds the
        start of the credits of each file id, ``None`` for a file without one.
        An ``intro`` can be passed like any other member.
        """
        if credits_start is not None:
            fields["credits"] = {"start": credits_start, "end": credits_start + 300}
        if versions is not None:
            fields["versions"] = [
                {
                    "file_id": file_id,
                    "duration": 7200,
                    **({} if start is None else {"credits": {"start": start, "end": start + 300}}),
                }
                for file_id, start in versions.items()
            ]
        return self.add_item(title, **fields)

    def add_viewing(
        self,
        day: date | str,
        watch_seconds: int,
        *,
        plays: int = 1,
        profile: Mapping[str, Any] | None = None,
        user: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Add a finished viewing, by the owner's first profile unless said otherwise."""
        account = user or self.owner
        row = {
            "day": str(day),
            "user_id": account["id"],
            "profile_id": (profile or self.profiles[account["id"]][0])["id"],
            "watch_seconds": watch_seconds,
            "plays": plays,
        }
        self.viewings.append(row)
        return row

    def add_release(
        self,
        title: str,
        when: date | datetime,
        *,
        kind: str = "episode",
        followed_by: Iterable[str] | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        """Add a row to the release calendar.

        ``when`` is a day, or a moment when the time of the airing is known.
        """
        number = next(self._ids)
        row: dict[str, Any] = {
            "content_id": f"{kind}-fake-{number:04d}",
            "type": kind,
            "title": title,
            "watched": False,
            "badges": [],
            "followed_by": None if followed_by is None else set(followed_by),
        }
        if isinstance(when, datetime):
            row["air_at"] = when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            row["air_date"] = when.date().isoformat()
            row["air_time"] = when.strftime("%H:%M")
        else:
            row["air_date"] = when.isoformat()
        row.update(fields)
        self.releases.append(row)
        return row

    def put_in_library(
        self, item: Mapping[str, Any] | str, library: Mapping[str, Any] | str
    ) -> None:
        """Let a library hold an item, beside those that hold it already."""
        content_id = item if isinstance(item, str) else item["content_id"]
        library_id = library if isinstance(library, str) else library["id"]
        self.item_libraries.setdefault(content_id, set()).add(library_id)

    def take_from_library(
        self, item: Mapping[str, Any] | str, library: Mapping[str, Any] | str
    ) -> None:
        """Let a library lose an item. Others may still hold it."""
        content_id = item if isinstance(item, str) else item["content_id"]
        library_id = library if isinstance(library, str) else library["id"]
        self.item_libraries.get(content_id, set()).discard(library_id)

    def add_home_section(
        self,
        title: str,
        items: Iterable[Mapping[str, Any]] = (),
        *,
        section_type: str = "continue_watching",
        section_id: str | None = None,
    ) -> dict[str, Any]:
        """Add a home row with its cards."""
        cards = [dict(item) for item in items]
        section: dict[str, Any] = {
            "id": section_id or f"section-{next(self._ids):04d}",
            "title": title,
            "section_type": section_type,
            "items": cards,
            "item_limit": 20,
            "total_count": len(cards),
            "customized": False,
            "featured": False,
            "is_custom": False,
        }
        self.home.append(section)
        return section

    def add_season(
        self,
        series: Mapping[str, Any],
        number: int,
        episodes: Iterable[Mapping[str, Any]] = (),
        **fields: Any,
    ) -> dict[str, Any]:
        """Add a season to a series. Its episodes are rows without type or series."""
        rows = [
            {
                "content_id": f"episode-fake-{next(self._ids):04d}",
                "season_number": number,
                "episode_number": index,
                "title": f"Episode {index}",
                "files": [],
                **episode,
            }
            for index, episode in enumerate(episodes, start=1)
        ]
        season: dict[str, Any] = {
            "content_id": f"season-fake-{next(self._ids):04d}",
            "season_number": number,
            "title": f"Season {number}",
            "episode_count": len(rows),
            **fields,
        }
        self.seasons.setdefault(series["content_id"], []).append(season)
        self.episodes[(series["content_id"], number)] = rows
        return season

    def add_artwork(
        self, key: str, data: bytes = b"\xff\xd8fake-jpeg", content_type: str | None = "image/jpeg"
    ) -> str:
        """Store artwork and return its signed, server-relative link.

        The link has no sub-path, as the server writes it. ``content_type``
        ``None`` serves the bytes without naming a type.
        """
        signature = secrets.token_hex(8)
        self._artwork[key] = (data, content_type, signature)
        return f"{API_PREFIX}/artwork/{quote(key)}?exp=1924992000&sig={signature}"

    # ---------------------------------------------------------------- faults

    def fail(
        self,
        path: str,
        status: int = 503,
        *,
        code: str | None = None,
        detail: str | None = None,
        headers: Mapping[str, str] | None = None,
        method: str | None = None,
        times: int | None = None,
        after: bool = False,
    ) -> Fault:
        """Answer matching requests with a problem document.

        ``path`` is matched below the API prefix and may hold ``*`` wildcards
        (``/admin/sessions/*/pause``, or ``*`` for everything). ``times``
        limits how many requests are affected. With ``after`` the operation
        runs first, so the error stands for an answer lost on the way back.
        """
        problem = _Problem(status, code, detail, headers=headers)
        return self._add_fault(Fault("fail", path, method, times, after, problem=problem))

    def rate_limit(
        self,
        path: str,
        retry_after: int | None = None,
        *,
        method: str | None = None,
        times: int | None = None,
    ) -> Fault:
        """Answer matching requests with 429, with ``Retry-After`` when given."""
        headers = {} if retry_after is None else {"Retry-After": str(retry_after)}
        return self.fail(path, 429, headers=headers, method=method, times=times)

    def respond(
        self,
        path: str,
        body: Any = "",
        *,
        status: int = 200,
        content_type: str | None = None,
        headers: Mapping[str, str] | None = None,
        method: str | None = None,
        times: int | None = None,
    ) -> Fault:
        """Answer matching requests with a fixed body instead of the operation.

        Text and bytes are sent as they are (``text/html`` unless told
        otherwise); anything else is sent as JSON. No credential is checked.
        """

        def answer() -> web.Response:
            if isinstance(body, (str, bytes)):
                payload = body.encode() if isinstance(body, str) else body
                kind = content_type or "text/html"
            else:
                payload = json.dumps(body).encode()
                kind = content_type or "application/json"
            return web.Response(
                status=status, body=payload, headers={**(headers or {}), "Content-Type": kind}
            )

        return self._add_fault(Fault("respond", path, method, times, answer=answer))

    def stall(self, path: str, *, method: str | None = None, times: int | None = None) -> Fault:
        """Hold matching requests unanswered until ``release()`` or ``close()``."""
        self._released.clear()
        return self._add_fault(Fault("stall", path, method, times))

    def release(self) -> None:
        """Let every stalled request go on to its normal answer, and stall no more."""
        self._faults = [fault for fault in self._faults if fault.kind != "stall"]
        self._released.set()

    def drop(
        self,
        path: str,
        *,
        method: str | None = None,
        times: int | None = None,
        after: bool = False,
    ) -> Fault:
        """Close the connection of matching requests without an answer.

        With ``after`` the operation runs first: the server did the work and
        the client never heard of it.
        """
        return self._add_fault(Fault("drop", path, method, times, after))

    def clear_faults(self) -> None:
        """Forget every fault and release what is stalled."""
        self._faults.clear()
        self._released.set()

    def _add_fault(self, fault: Fault) -> Fault:
        self._faults.append(fault)
        return fault

    # ----------------------------------------------------------- request log

    def requests_to(self, path: str, *, method: str | None = None) -> list[RecordedRequest]:
        """Recorded requests to a path below the API prefix, oldest first.

        ``path`` may hold ``*`` wildcards.
        """
        return [
            record
            for record in self.requests
            if fnmatchcase(record.path, path) and (method is None or record.method == method)
        ]

    def clear_requests(self) -> None:
        """Forget the requests recorded so far."""
        self.requests.clear()

    async def wait_until(
        self, condition: Callable[[], bool], *, within: float = 5.0, what: str = "a condition"
    ) -> None:
        """Wait until ``condition()`` holds.

        It is checked again after every request and every socket event the
        fake sees. ``TimeoutError`` is raised after ``within`` seconds, so a
        test that waits for something that never comes fails instead of hanging.
        """
        try:
            async with asyncio.timeout(within):
                while not condition():
                    self._activity.clear()
                    await self._activity.wait()
        except TimeoutError:
            raise TimeoutError(f"the fake Silo server waited {within} s for {what}") from None

    async def wait_for_request(
        self, path: str, *, method: str | None = None, count: int = 1, within: float = 5.0
    ) -> RecordedRequest:
        """Return the ``count``-th request to a path once the fake has answered it."""

        def answered() -> list[RecordedRequest]:
            return [
                record
                for record in self.requests_to(path, method=method)
                if record.status is not None
            ]

        await self.wait_until(
            lambda: len(answered()) >= count, within=within, what=f"request {count} to {path}"
        )
        return answered()[count - 1]

    def _pulse(self) -> None:
        self._activity.set()

    # ---------------------------------------------------------------- events

    @property
    def open_sockets(self) -> list[FakeSocket]:
        """Events sockets that are still connected."""
        return [socket for socket in self.sockets if not socket.closed]

    @property
    def tickets(self) -> list[str]:
        """Tickets that were minted and not used yet."""
        return list(self._tickets)

    def expire_tickets(self) -> None:
        """Forget every unused ticket, as if their 30 seconds had passed."""
        self._tickets.clear()

    async def wait_for_socket(self, count: int = 1, *, within: float = 5.0) -> FakeSocket:
        """Return the ``count``-th events socket once the fake has greeted it."""
        await self.wait_until(
            lambda: len(self.sockets) >= count, within=within, what=f"events socket {count}"
        )
        return self.sockets[count - 1]

    async def emit(self, channel: str, event: str, data: Any = None) -> dict[str, Any]:
        """Send an event to every socket subscribed to its channel.

        Returns the frame that was sent.
        """
        frame = {
            "type": "event",
            "channel": channel,
            "event": event,
            "event_id": f"fake-event-{next(self._ids):06d}",
            "timestamp": timestamp(),
            "data": data,
        }
        for socket in self.open_sockets:
            if channel in socket.subscribed:
                # A client that is just leaving misses the event, as it would.
                with contextlib.suppress(ConnectionError):
                    await socket.send(frame)
        return frame

    async def close_sockets(self, code: int = 1000, reason: str = "") -> None:
        """Close every open events socket with a close code."""
        for socket in self.open_sockets:
            await socket.close(code, reason)

    def _events_role(
        self, key: FakeKey, user: Mapping[str, Any], profile: Mapping[str, Any] | None
    ) -> str | None:
        """Decide how a key opens the events socket, if it may at all."""
        if MONITOR in key.scopes and profile is None and user["role"] == "admin":
            return "monitor"
        if any(scope in key.scopes for scope in EVENT_SCOPE_CHANNELS):
            return "user"
        return None

    # -------------------------------------------------------------- dispatch

    async def _dispatch(self, request: web.Request) -> web.StreamResponse:
        record = await self._record(request)
        request_id = f"{next(self._ids):024d}"
        try:
            try:
                response = await self._serve(request, record)
            except _Problem as problem:
                response = self._problem_response(problem, record, request_id)
            if response is None:
                # The connection was dropped; whatever is returned goes nowhere.
                return web.Response()
            if not response.prepared:
                response.headers["X-Request-ID"] = request_id
                record.status = response.status
            return response
        except Exception as err:
            self.crashes.append(err)
            raise
        finally:
            self._pulse()

    async def _record(self, request: web.Request) -> RecordedRequest:
        raw = await request.read()
        text = raw.decode("utf-8", "replace")
        body = None
        if raw:
            with contextlib.suppress(ValueError):
                body = json.loads(text)
        raw_path = request.raw_path.split("?", 1)[0]
        prefix = f"{self.base_path}{API_PREFIX}"
        relative = raw_path[len(prefix) :] if raw_path.startswith(f"{prefix}/") else raw_path
        record = RecordedRequest(
            method=request.method,
            path=unquote(relative),
            raw_path=raw_path,
            query=dict(request.query),
            query_items=list(request.query.items()),
            headers=request.headers.copy(),
            body=body,
            text=text,
        )
        self.requests.append(record)
        return record

    async def _serve(
        self, request: web.Request, record: RecordedRequest
    ) -> web.StreamResponse | None:
        if self.redirect_to is not None:
            target = f"{self.redirect_to}{request.raw_path.removeprefix(self.base_path)}"
            return web.Response(status=self.redirect_status, headers={"Location": target})
        early = self._fault_for(record, after=False)
        if early is not None:
            answer = await self._apply_fault(early, request)
            if early.kind != "stall":
                return answer
        operation, params = self._route(record)
        call = _Call(request, record, params)
        self._admit(operation, call)
        result = operation.handler(self, call)
        if inspect.isawaitable(result):
            result = await result
        late = self._fault_for(record, after=True)
        if late is not None:
            return await self._apply_fault(late, request)
        if isinstance(result, web.StreamResponse):
            return result
        if result is None:
            return web.Response(status=204)
        return web.json_response(result)

    def _fault_for(self, record: RecordedRequest, *, after: bool) -> Fault | None:
        for fault in self._faults:
            if fault.matches(record, after=after):
                fault.hits += 1
                if fault.remaining is not None:
                    fault.remaining -= 1
                return fault
        return None

    async def _apply_fault(self, fault: Fault, request: web.Request) -> web.StreamResponse | None:
        if fault.kind == "fail" and fault.problem is not None:
            raise fault.problem
        if fault.kind == "respond" and fault.answer is not None:
            return fault.answer()
        if fault.kind == "stall":
            # A test may be waiting for the request to arrive.
            self._pulse()
            await self._released.wait()
            return None
        if request.transport is not None:
            request.transport.close()
        return None

    def _problem_response(
        self, problem: _Problem, record: RecordedRequest, request_id: str
    ) -> web.Response:
        if record.path == "/events/ws":
            # The socket handshake is refused in plain text.
            return web.Response(status=problem.status, text=problem.detail, headers=problem.headers)
        document: dict[str, Any] = {
            "type": f"{PROBLEM_BASE}{problem.code}",
            "title": problem.code.replace("_", " ").capitalize(),
            "status": problem.status,
            "detail": problem.detail,
            "instance": f"urn:silo:request:{request_id}",
        }
        if problem.errors:
            document["errors"] = problem.errors
        return web.Response(
            status=problem.status,
            body=json.dumps(document).encode(),
            headers={**problem.headers, "Content-Type": "application/problem+json"},
        )

    def _route(self, record: RecordedRequest) -> tuple[_Operation, dict[str, str]]:
        prefix = f"{self.base_path}{API_PREFIX}/"
        if record.raw_path.startswith(prefix):
            segments = record.raw_path[len(prefix) :].split("/")
            for operation in _OPERATIONS:
                params = operation.match(record.method, segments)
                if params is not None:
                    return operation, params
        raise _Problem(404, "not_found", "No such operation.")

    def _admit(self, operation: _Operation, call: _Call) -> None:
        """Run the checks the server makes before an operation."""
        request = call.request
        if operation.access != "public":
            self._authenticate(operation, call)
        accept = request.headers.get("Accept")
        if (
            accept
            and "socket" not in request.headers.get("Upgrade", "").lower()
            and not any(kind in accept for kind in ("*/*", "application/*", "application/json"))
            and not call.record.path.startswith("/artwork/")
        ):
            raise _Problem(406, "not_acceptable", "The operation answers with JSON.")
        for name in request.query:
            if name not in operation.query:
                raise _invalid(f"query.{name}", "unknown_parameter", "unexpected query parameter")
        if operation.body == "none":
            return
        if not call.record.text:
            if operation.body == "required":
                raise _invalid("body", "required", "expected a JSON body")
            return
        if request.content_type != "application/json":
            raise _Problem(415, "unsupported_media_type", "The body must be application/json.")
        try:
            body = json.loads(call.record.text)
        except ValueError:
            raise _Problem(400, "malformed_request", "The body is not JSON.") from None
        if not isinstance(body, dict):
            raise _invalid("body", "invalid_type", "expected an object")
        call.body = body

    def _authenticate(self, operation: _Operation, call: _Call) -> None:
        secret = call.record.bearer
        key = self.keys.get(secret) if secret else None
        user = self.users.get(key.user_id) if key else None
        if key is None or user is None or not user["enabled"]:
            raise _Problem(401, "unauthorized", "The credential is missing or not valid.")
        call.key, call.user = key, user
        self._spend(key)
        if key.scopes and (
            not operation.scopes.intersection(key.scopes) or not _plain_path(call.record.raw_path)
        ):
            raise _forbidden("The key's scopes do not admit this operation.")
        if operation.access == "admin" and (user["role"] != "admin" or key.profile_id):
            raise _forbidden("The operation needs an administrator.")
        # An empty header counts as absent.
        named = call.request.headers.get("X-Profile-Id") or None
        if key.profile_id is not None:
            if named not in (None, key.profile_id):
                raise _forbidden("A profile key acts as its own profile only.")
            named = key.profile_id
        if operation.profile == "ignored":
            return
        if named is None:
            if operation.profile == "required":
                raise _invalid("header.x-profile-id", "required", "expected X-Profile-Id")
            return
        profile = next((row for row in self.profiles[user["id"]] if row["id"] == named), None)
        if profile is None:
            # The contract only says the profile must belong to the account.
            raise _forbidden("The profile does not belong to this account.")
        if profile["has_pin"] and not self.keys_skip_pin:
            raise _Problem(
                403, "profile_verification_required", "The profile is locked with a PIN."
            )
        call.profile = profile

    def _spend(self, key: FakeKey) -> None:
        """Take one request out of a key's budget, or refuse it."""
        if self.key_budget is None:
            return
        now = self.clock()
        tokens, then = self._buckets.get(key.key_id, (float(self.key_budget), now))
        tokens = min(float(self.key_budget), tokens + (now - then) * self.key_rate)
        if tokens < 1:
            self._buckets[key.key_id] = (tokens, now)
            # Whole seconds and one more, so a client that waits never comes early.
            wait = int((1 - tokens) / self.key_rate) + 1
            raise _Problem(429, headers={"Retry-After": str(wait)})
        self._buckets[key.key_id] = (tokens - 1, now)

    def _page(self, call: _Call, rows: list[Any]) -> dict[str, Any]:
        """Cut one page out of a collection."""
        limit = call.number("limit", 50, 1, 200)
        offset = _decode_cursor(call.request.query.get("cursor"))
        size = min(limit, self.max_page_size or limit)
        page: dict[str, Any] = {"has_more": offset + size < len(rows)}
        if page["has_more"]:
            page["next_cursor"] = _encode_cursor(offset + size)
        return {"items": rows[offset : offset + size], "page": page}

    def _feature(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """A capability document for a caller the operation admitted."""
        return {**document, "allowed": document.get("state") == "available"}

    # ---------------------------------------------------------------- system

    @_operation("GET", "/system/info", access="public")
    def _get_system_info(self, call: _Call) -> Any:
        return self.system_info

    @_operation("GET", "/system/identity", access="public")
    def _get_identity(self, call: _Call) -> Any:
        return self.identity

    # --------------------------------------------------------------- account

    @_operation("GET", "/account/me", scopes=ACCOUNT_SCOPES)
    def _get_account(self, call: _Call) -> Any:
        user = call.user or {}
        return {
            "id": user["id"],
            "username": user["username"],
            "email": user["email"],
            "role": user["role"],
            "permissions": list(user["permissions"]),
            "download_allowed": True,
            "password_change_required": user["password_change_required"],
        }

    @_operation("GET", "/profiles", scopes=ACCOUNT_SCOPES, profile="optional")
    def _list_profiles(self, call: _Call) -> Any:
        profiles = self.profiles[(call.user or {})["id"]]
        if call.key is not None and call.key.profile_id is not None:
            # A profile key is shown its own profile only.
            profiles = [row for row in profiles if row["id"] == call.key.profile_id]
        return {
            "items": profiles,
            "avatar_upload_enabled": True,
            "max_advisory_age_supported": True,
            "requests_allowed_supported": True,
            "require_advisory_age_supported": True,
        }

    @_operation("POST", "/admin/api-keys", access="admin", body="required")
    def _create_key(self, call: _Call) -> Any:
        _check_body(
            call.body,
            required={"label": _text(1)},
            optional={"scopes": _is_scope_list, "user_id": _text(1)},
        )
        scopes = call.body.get("scopes") or []
        if any(scope not in KNOWN_SCOPES for scope in scopes):
            raise _invalid("body.scopes", "unknown_scope", "the server does not know this scope")
        owner = self.users.get(call.body.get("user_id") or (call.user or {})["id"])
        if owner is None:
            raise _invalid("body.user_id", "unknown_user", "no such account")
        secret = self.add_key(user=owner, scopes=scopes, label=call.body["label"])
        key = self.keys[secret]
        document = {
            "id": key.key_id,
            "key": secret,
            "label": key.label,
            "scopes": list(key.scopes),
            "user_id": key.user_id,
            "rate_tier": key.rate_tier,
            "created_at": key.created_at,
        }
        return web.json_response(
            document,
            status=201,
            headers={"Location": f"{API_PREFIX}/admin/api-keys/{key.key_id}", "ETag": key.etag},
        )

    @_operation("DELETE", "/admin/api-keys/{id}", access="admin")
    async def _delete_key(self, call: _Call) -> Any:
        key = next((row for row in self.keys.values() if row.key_id == call.params["id"]), None)
        if key is None:
            raise _Problem(404, "not_found", "No such API key.")
        # The deletion is guarded: it needs the current validator, or "*".
        condition = call.request.headers.get("If-Match")
        if not condition:
            raise _Problem(428, "precondition_required", "If-Match is required.")
        if condition.strip() not in ("*", key.etag):
            raise _Problem(
                412, "precondition_failed", "The key changed.", headers={"ETag": key.etag}
            )
        await self.revoke_key(key.secret)

    # --------------------------------------------------------------- artwork

    @_operation("GET", "/artwork/{key+}", access="public", query=("exp", "sig"))
    def _get_artwork(self, call: _Call) -> Any:
        stored = self._artwork.get(call.params["key"])
        query = call.request.query
        if stored is None or "exp" not in query or query.get("sig") != stored[2]:
            raise _Problem(404, "not_found", "No such artwork.")
        data, content_type, _ = stored
        # aiohttp names a type of its own unless the header is there, so "no
        # type" is sent as an empty one.
        return web.Response(body=data, headers={"Content-Type": content_type or ""})

    # -------------------------------------------------------------- sessions

    @_operation(
        "GET",
        "/admin/sessions",
        access="admin",
        scopes=(MONITOR,),
        query=("limit", "cursor", "user_id", "include_egress"),
    )
    def _list_sessions(self, call: _Call) -> Any:
        call.flag("include_egress")
        rows = list(self.sessions.values())
        user_id = call.request.query.get("user_id")
        if user_id:
            rows = [row for row in rows if row["user_id"] == user_id]
        return self._page(call, rows)

    @_operation(
        "GET",
        "/admin/sessions/capabilities",
        access="admin",
        scopes=(MONITOR, "admin:sessions:summary:read"),
    )
    def _get_session_features(self, call: _Call) -> Any:
        return self._feature(self.session_features)

    @_operation(
        "GET", "/admin/sessions/command-capabilities", access="admin", scopes=(MONITOR, CONTROL)
    )
    def _get_command_features(self, call: _Call) -> Any:
        return self._feature(self.command_features)

    def _command(self, call: _Call, action: str) -> Any:
        """Apply one sequenced command the way the server's ledger does."""
        checks = {
            "deadline_ms": _integer(0, 10000),
            "reason": _text(0, 1024),
        }
        required = {"command_id": _is_uuid, "sequence": _integer(1, _MAX_SEQUENCE)}
        if action == "message":
            required["message"] = _text(1, 2048)
            checks["title"] = _text(0, 256)
        _check_body(call.body, required=required, optional=checks)
        session_id = call.params["session_id"]
        if not self.playback_control:
            raise _Problem(503, "dependency_unavailable", "Playback control is not available.")
        ledger = self._ledgers.get(session_id) or _Ledger()
        command_id, sequence = call.body["command_id"], call.body["sequence"]
        fingerprint = json.dumps([action, call.body], sort_keys=True)
        known = ledger.receipts.get(command_id)
        if known is not None:
            # The ledger answers a repeated identity even when the command it
            # names ended the session. The contract does not say which check
            # comes first; a replay could not be safe the other way around.
            if known[0] != fingerprint:
                raise _Problem(409, "idempotency_conflict", "The identity was used before.")
            return {**known[1], "outcome": "replayed"}
        session = self.sessions.get(session_id)
        if session is None:
            raise _Problem(404, "not_found", "No such playback session.")
        self._ledgers[session_id] = ledger
        if sequence <= ledger.latest:
            raise _Problem(
                409,
                "conflict",
                "A newer command was applied already.",
                headers={"X-Silo-Latest-Sequence": str(ledger.latest)},
            )
        delivery = "acknowledged" if action == "message" else "dispatched"
        if not session["has_playback_control"]:
            if action != "stop":
                raise _Problem(409, "conflict", "The session has no live control lane.")
            delivery = "fallback_scheduled"
        ledger.latest = sequence
        receipt = {
            "command_id": command_id,
            "sequence": sequence,
            "outcome": "applied",
            "delivery": delivery,
        }
        ledger.receipts[command_id] = (fingerprint, receipt)
        self.commands.append({"session_id": session_id, "action": action, **call.body})
        if action == "stop":
            self.sessions.pop(session_id, None)
        elif action != "message":
            session["is_paused"] = action == "pause"
            session["lifecycle_seq"] = next(self._ids)
            session["updated_at"] = timestamp()
        return web.json_response(receipt, status=202)

    @_operation(
        "POST",
        "/admin/sessions/{session_id}/pause",
        access="admin",
        scopes=(CONTROL,),
        body="required",
    )
    def _pause(self, call: _Call) -> Any:
        return self._command(call, "pause")

    @_operation(
        "POST",
        "/admin/sessions/{session_id}/resume",
        access="admin",
        scopes=(CONTROL,),
        body="required",
    )
    def _resume(self, call: _Call) -> Any:
        return self._command(call, "resume")

    @_operation(
        "POST",
        "/admin/sessions/{session_id}/stop",
        access="admin",
        scopes=(CONTROL,),
        body="required",
    )
    def _stop(self, call: _Call) -> Any:
        return self._command(call, "stop")

    @_operation(
        "POST",
        "/admin/sessions/{session_id}/message",
        access="admin",
        scopes=(CONTROL,),
        body="required",
    )
    def _message(self, call: _Call) -> Any:
        return self._command(call, "message")

    @_operation(
        "POST",
        "/admin/sessions/{session_id}/terminate",
        access="admin",
        scopes=(CONTROL,),
        body="required",
    )
    def _terminate(self, call: _Call) -> Any:
        _check_body(call.body, optional={"reason": _text(0, 1024)})
        session_id = call.params["session_id"]
        receipt = {
            "session_id": session_id,
            "authority_revoked": True,
            "durable_state": "stopped",
        }
        if self.sessions.pop(session_id, None) is None:
            if session_id not in self._terminated:
                raise _Problem(404, "not_found", "No such playback session.")
            # Repeating a terminate converges on the first outcome.
            return {
                **receipt,
                "already_revoked": True,
                "client_notified": False,
                "delivery": "none",
            }
        self._terminated.add(session_id)
        self.commands.append({"session_id": session_id, "action": "terminate", **call.body})
        return {
            **receipt,
            "already_revoked": False,
            "client_notified": True,
            "delivery": "dispatched",
            "command_id": str(uuid.uuid4()),
        }

    @_operation("GET", "/admin/playback-history/{session_id}", access="admin", scopes=(MONITOR,))
    def _get_history_entry(self, call: _Call) -> Any:
        entry = self.history.get(call.params["session_id"])
        if entry is None:
            raise _Problem(404, "not_found", "No such history entry.")
        return entry

    # ---------------------------------------------------------------- events

    @_operation(
        "GET",
        "/events/capabilities",
        scopes=(MONITOR, *EVENT_SCOPE_CHANNELS),
        profile="optional",
    )
    def _get_events_features(self, call: _Call) -> Any:
        # The document answers any owner; ``allowed`` says who may mint a ticket.
        assert call.key is not None and call.user is not None
        role = self._events_role(call.key, call.user, call.profile)
        available = self.events_features.get("state") == "available"
        return {**self.events_features, "allowed": available and role is not None}

    @_operation(
        "POST",
        "/events/ws-ticket",
        scopes=(MONITOR, *EVENT_SCOPE_CHANNELS),
        profile="optional",
    )
    def _create_ticket(self, call: _Call) -> Any:
        assert call.key is not None and call.user is not None
        role = self._events_role(call.key, call.user, call.profile)
        if role is None:
            raise _forbidden("This credential may not open the events socket.")
        if self.events_features.get("state") != "available":
            raise _Problem(
                503,
                "dependency_unavailable",
                "The event service is not available.",
                headers={"Retry-After": "5"},
            )
        ticket = f"tkt{next(self._ids):04d}{secrets.token_hex(8)}"
        self._tickets[ticket] = _Grant(call.key, role, call.profile["id"] if call.profile else None)
        return {
            "ticket": ticket,
            "expires_in": 30,
            "max_connection_seconds": 14400,
            "protocol": EVENTS_PROTOCOL,
        }

    @_operation("GET", "/events/ws", access="public", query=("channels",))
    async def _open_events_socket(self, call: _Call) -> Any:
        request = call.request
        offered = tuple(
            part.strip()
            for part in request.headers.get("Sec-WebSocket-Protocol", "").split(",")
            if part.strip()
        )
        presented = [
            part.removeprefix("silo.ticket.") for part in offered if part.startswith("silo.ticket.")
        ]
        if (
            request.headers.get("Upgrade", "").lower() != "websocket"
            or EVENTS_PROTOCOL not in offered
            or len(presented) != 1
        ):
            # A malformed upgrade does not consume a ticket.
            raise _Problem(400, detail="The events socket handshake is malformed.")
        ticket = presented[0]
        grant = self._tickets.pop(ticket, None)
        if grant is None or grant.key.secret not in self.keys:
            raise _Problem(401, detail="The ticket is unknown, used or expired.")
        selected = self.socket_protocol.format(ticket=ticket) if self.socket_protocol else None
        # The server waits a second for the close reply, then drops the connection.
        socket = web.WebSocketResponse(protocols=(selected,) if selected else (), timeout=1.0)
        await socket.prepare(request)
        call.record.status = 101
        declared = tuple(
            channel for channel in request.query.get("channels", "").split(",") if channel
        )
        connection = FakeSocket(
            self, request, socket, grant, ticket=ticket, offered=offered, declared=declared
        )
        await connection._run()
        return socket

    # ----------------------------------------------------------- admin reads

    @_operation(
        "GET",
        "/admin/users",
        access="admin",
        scopes=(MONITOR,),
        query=("limit", "cursor", "identity"),
    )
    def _list_users(self, call: _Call) -> Any:
        rows = list(self.users.values())
        identity = (call.request.query.get("identity") or "").strip().casefold()
        if identity:
            rows = [
                row
                for row in rows
                if identity in (row["username"].casefold(), row["email"].casefold())
            ]
        return self._page(call, rows)

    @_operation("GET", "/admin/users/{id}/profiles", access="admin", scopes=(MONITOR,))
    def _list_user_profiles(self, call: _Call) -> Any:
        if call.params["id"] not in self.users:
            raise _Problem(404, "not_found", "No such account.")
        members = ("id", "name", "has_pin", "is_primary", "is_child", "avatar", "avatar_source")
        items = []
        for profile in self.profiles[call.params["id"]]:
            row = {name: profile[name] for name in members}
            row["last_seen_at"] = profile.get("last_seen_at")
            if profile.get("avatar_url"):
                row["avatar_url"] = profile["avatar_url"]
            items.append(row)
        return {"items": items}

    @_operation(
        "GET", "/admin/devices", access="admin", scopes=(MONITOR,), query=("limit", "cursor")
    )
    def _list_devices(self, call: _Call) -> Any:
        return self._page(call, self.devices)

    @_operation("GET", "/admin/server/status", access="admin", scopes=(MONITOR,))
    def _get_server_status(self, call: _Call) -> Any:
        return self.server_status

    @_operation("GET", "/admin/system/resources", access="admin", scopes=(MONITOR,))
    def _get_resources(self, call: _Call) -> Any:
        document = copy.deepcopy(self.resources)
        if call.scoped:
            # The monitoring scope never reads filesystem paths.
            for disk in (document.get("system") or {}).get("disks", []):
                disk.pop("path", None)
        return document

    @_operation("GET", "/admin/requests/counts", access="admin", scopes=(MONITOR,))
    def _get_request_counts(self, call: _Call) -> Any:
        if not self.media_requests:
            return self.request_counts
        views = [_request_view(row) for row in self.media_requests.values()]
        return {
            **{name: views.count(name) for name in _REQUEST_VIEWS},
            "requests_enabled": self.request_counts["requests_enabled"],
        }

    @_operation(
        "GET",
        "/admin/requests",
        access="admin",
        scopes=(MONITOR,),
        query=(
            "view",
            "status",
            "outcome",
            "media_type",
            "requested_by_user_id",
            "q",
            "limit",
            "cursor",
        ),
    )
    def _list_requests(self, call: _Call) -> Any:
        query = call.request.query
        for name in ("status", "outcome", "media_type", "requested_by_user_id"):
            if name in query:
                raise NotImplementedError(f"the fake does not implement {name}")
        call.number("limit", 50, 1, 50)
        view = query.get("view")
        if view is not None and view not in _REQUEST_VIEWS:
            raise _invalid("query.view", "invalid_value", "expected a known view")
        wanted = query.get("q", "").strip()
        rows = [
            row
            for row in self.media_requests.values()
            if (view is None or _request_view(row) == view)
            and (wanted.casefold() in row["title"].casefold() or wanted == row["tmdb_id"])
        ]
        rows.sort(key=lambda row: row["created_at"], reverse=True)
        return self._page(call, rows)

    def _decide(self, call: _Call, admitted: Iterable[str], **changes: str) -> Any:
        _check_body(call.body, optional={"reason": _text()})
        row = self.media_requests.get(call.params["id"])
        if row is None:
            raise _Problem(404, "not_found", "Request not found.")
        if row["outcome"] != "active" or row["status"] not in admitted:
            raise _Problem(409, "conflict", "The request is not in a state that allows this.")
        # Requests that are switched off do not keep an administrator from deciding.
        row.update(changes)
        row["updated_at"] = timestamp()
        if call.body.get("reason"):
            row["outcome_reason"] = call.body["reason"]
        return row

    @_operation("POST", "/admin/requests/{id}/approve", access="admin", body="optional")
    def _approve_request(self, call: _Call) -> Any:
        return self._decide(call, ("pending",), status="approved")

    @_operation("POST", "/admin/requests/{id}/decline", access="admin", body="optional")
    def _decline_request(self, call: _Call) -> Any:
        return self._decide(call, ("pending", "approved"), outcome="declined")

    @_operation("GET", "/admin/issues/counts", access="admin", scopes=(MONITOR,))
    def _get_issue_counts(self, call: _Call) -> Any:
        return self.issue_counts

    @_operation("GET", "/admin/backups", access="admin")
    def _get_backups(self, call: _Call) -> Any:
        return self.backups

    @_operation("POST", "/admin/backups", access="admin")
    def _start_backup(self, call: _Call) -> Any:
        if self.backups["busy"]:
            raise _Problem(409, "conflict", "Another backup or restore is running.")
        started = timestamp()
        backup_id = f"backup-{next(self._ids):04d}"
        self.backups["busy"] = True
        self.backups["active"] = {
            "backup_id": backup_id,
            "operation": "backup",
            "started_at": started,
            "progress": 0,
            "message": "",
        }
        return web.json_response(
            {"id": backup_id, "kind": "manual", "status": "in_progress"}, status=202
        )

    def finish_backup(self, status: str = "complete") -> None:
        """End the running backup."""
        active = self.backups.pop("active")
        now = timestamp()
        self.backups["busy"] = False
        self.backups["last_run"] = {
            "id": active["backup_id"],
            "kind": "manual",
            "status": status,
            "started_at": active["started_at"],
            "finished_at": now,
        }
        if status.startswith("complete"):
            self.backups["last_success_at"] = now

    @staticmethod
    def _day(call: _Call, name: str) -> date | None:
        """Read a query parameter that holds a calendar date."""
        value = call.request.query.get(name)
        if value is None:
            return None
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise _invalid(f"query.{name}", "invalid", "expected YYYY-MM-DD") from None

    @staticmethod
    def _zone(call: _Call, name: str) -> tzinfo:
        """Read a query parameter that names a time zone. Absent is UTC."""
        zone = call.request.query.get(name) or "UTC"
        if zone == "UTC":
            return UTC  # known without a time zone database, which Windows lacks
        try:
            return ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise _invalid(f"query.{name}", "invalid", "expected an IANA time zone") from None

    @_operation("GET", "/admin/insights/capabilities", access="admin", scopes=(MONITOR,))
    def _get_insights_features(self, call: _Call) -> Any:
        return self._feature(self.insights_features)

    @_operation(
        "GET",
        "/admin/insights/people",
        access="admin",
        scopes=(MONITOR,),
        query=(
            "range",
            "from_date",
            "to_date",
            "tz",
            "limit",
            "offset",
            "sort",
            "dir",
            "search",
            "library_id",
            "refresh",
        ),
    )
    def _list_people(self, call: _Call) -> Any:
        """Only the custom range is served; it needs both of its days."""
        self._zone(call, "tz")
        if call.request.query.get("range") != "custom":
            raise _invalid("query.range", "invalid", "this fake knows the custom range only")
        first, last = self._day(call, "from_date"), self._day(call, "to_date")
        if first is None or last is None or last < first:
            raise _invalid("query.from_date", "invalid", "a custom range needs both days")
        limit = call.number("limit", 50, 1, 100)
        offset = call.number("offset", 0, 0, 10000)

        def total(rows: list[dict[str, Any]]) -> dict[str, Any]:
            plays = sum(row["plays"] for row in rows)
            return {
                "watch_seconds": sum(row["watch_seconds"] for row in rows),
                "plays": plays,
                "completed_plays": plays,
                "sessions": len(rows),
                "is_live": False,
            }

        found = [row for row in self.viewings if first <= date.fromisoformat(row["day"]) <= last]
        accounts = []
        # Whether Silo lists an account that watched nothing is not in the
        # contract. This fake leaves it out, like a profile that did not.
        for user_id in dict.fromkeys(row["user_id"] for row in found):
            own = [row for row in found if row["user_id"] == user_id]
            names = {row["id"]: row["name"] for row in self.profiles[user_id]}
            accounts.append(
                {
                    "user_id": user_id,
                    "username": self.users[user_id]["username"],
                    **total(own),
                    "profiles": [
                        {
                            "profile_id": profile_id,
                            "profile_name": names.get(profile_id, ""),
                            **total([row for row in own if row["profile_id"] == profile_id]),
                        }
                        for profile_id in dict.fromkeys(row["profile_id"] for row in own)
                    ],
                }
            )
        return {
            "accounts": accounts[offset : offset + min(limit, self.max_page_size or limit)],
            "top_profiles": [],
            "total_accounts": len(accounts),
            "total_watch_seconds": sum(row["watch_seconds"] for row in found),
            "from": first.isoformat(),
            "to": last.isoformat(),
            "tz": call.request.query.get("tz") or "UTC",
        }

    @_operation("GET", "/admin/stats", access="admin", query=("refresh",))
    def _get_stats(self, call: _Call) -> Any:
        call.flag("refresh")
        return {**self.stats, "active_streams": len(self.sessions)}

    @_operation(
        "GET",
        "/admin/catalog/items",
        access="admin",
        scopes=(MONITOR, "admin:catalog:paths"),
        query=(
            "limit",
            "cursor",
            "library_id",
            "type",
            "added_after",
            "content_ids",
            "include_people",
            "include_file_paths",
        ),
    )
    def _list_admin_items(self, call: _Call) -> Any:
        query = call.request.query
        for name in ("added_after", "include_people"):
            if name in query:
                raise NotImplementedError(f"the fake does not implement {name}")
        if call.flag("include_file_paths"):
            if call.scoped and "admin:catalog:paths" not in call.key.scopes:
                raise _forbidden("The key may not read file paths.")
            raise NotImplementedError("the fake does not implement include_file_paths")
        wanted = query.getall("content_ids", [])
        if len(wanted) > 200:
            raise _invalid("query.content_ids", "too_many", "expected at most 200 ids")
        enabled = {library["id"] for library in self.libraries if library["enabled"]}
        rows = []
        for content_id, item in sorted(self.items.items()):
            held_by = enabled & self.item_libraries.get(content_id, set())
            if (
                not held_by
                or item["type"] not in ("movie", "series", "episode")
                or (wanted and content_id not in wanted)
                or (query.get("type") and item["type"] != query["type"])
                or (query.get("library_id") and query["library_id"] not in held_by)
            ):
                continue
            rows.append(
                {
                    "content_id": content_id,
                    "title": item["title"],
                    "type": item["type"],
                    "added_at": item["added_at"],
                    "library_ids": sorted(held_by),
                    "versions": [],
                    **{name: item[name] for name in _LISTING_MEMBERS if item.get(name)},
                }
            )
        return self._page(call, rows)

    # ------------------------------------------------------------- libraries

    @_operation("GET", "/libraries", access="admin")
    def _list_libraries(self, call: _Call) -> Any:
        return {"items": self.libraries}

    @_operation(
        "GET",
        "/user/libraries",
        scopes=("catalog:read", "libraries:read"),
        profile="optional",
        query=("include_hidden",),
    )
    def _list_user_libraries(self, call: _Call) -> Any:
        call.flag("include_hidden")
        members = ("id", "name", "type", "sort_order", "box_sets_enabled")
        return {
            "items": [
                {name: library[name] for name in members}
                for library in self.libraries
                if library["enabled"]
            ]
        }

    @_operation("GET", "/scan/capabilities", access="admin")
    def _get_scan_features(self, call: _Call) -> Any:
        return self._feature(self.scan_features)

    def _library(self, library_id: Any) -> dict[str, Any]:
        library = next((row for row in self.libraries if row["id"] == library_id), None)
        if library is None:
            raise _Problem(404, "not_found", "No such library.")
        return library

    @_operation("POST", "/scan", access="admin", body="required")
    def _start_scan(self, call: _Call) -> Any:
        _check_body(call.body, optional={"library_id": _text(1), "path": _text()})
        if "library_id" not in call.body and "path" not in call.body:
            raise _invalid("body.library_id", "required", "name a library or a path")
        library_id = call.body.get("library_id")
        if library_id is not None:
            self._library(library_id)
        elif not self.libraries:
            raise _Problem(404, "not_found", "No library holds this path.")
        else:
            library_id = self.libraries[0]["id"]
        self.scans.append(dict(call.body))
        document = {
            "library_id": library_id,
            "mode": "subtree" if "path" in call.body else "library",
            "status": "accepted",
        }
        return web.json_response(document, status=202)

    @_operation("POST", "/libraries/{id}/refresh-metadata", access="admin", body="optional")
    def _refresh_metadata(self, call: _Call) -> Any:
        _check_body(call.body, optional={"mode": lambda value: value in ("quick", "full")})
        library = self._library(call.params["id"])
        job_id = f"job-{next(self._ids):04d}"
        # The contract types kind and state as plain strings; these are samples.
        job = {
            "id": job_id,
            "kind": "metadata_refresh",
            "state": "queued",
            "terminal": False,
            "cancelable": True,
            "created_at": timestamp(),
            "library_id": library["id"],
            "mode": call.body.get("mode", "quick"),
        }
        self.jobs[job_id] = job
        return web.json_response(
            self._job_document(job),
            status=202,
            headers={"Location": f"{API_PREFIX}/library-jobs/{job_id}"},
        )

    @staticmethod
    def _job_document(job: Mapping[str, Any]) -> dict[str, Any]:
        # library_id and mode are the fake's own notes, not members of the job.
        return {name: value for name, value in job.items() if name not in ("library_id", "mode")}

    @_operation("GET", "/library-jobs/{job_id}", profile="optional")
    def _get_job(self, call: _Call) -> Any:
        job = self.jobs.get(call.params["job_id"])
        if job is None:
            raise _Problem(404, "not_found", "No such job.")
        return self._job_document(job)

    # --------------------------------------------------------------- catalog

    def _state(self, call: _Call, content_id: str) -> dict[str, Any]:
        """Watch state of an item for the acting profile."""
        who = ((call.user or {})["id"], (call.profile or {})["id"], content_id)
        return {
            # What an item says itself, such as the counts of a series.
            **self.items.get(content_id, {}).get("user_state", {}),
            "in_watchlist": False,
            "is_favorite": who in self.favorites,
            "not_interested": False,
            "played": who in self.watched,
        }

    @_operation(
        "GET", "/catalog", scopes=("catalog:read",), profile="required", query=_CATALOG_QUERY
    )
    def _list_catalog(self, call: _Call) -> Any:
        query = call.request.query
        rows = [_listed(item) for item in self.items.values()]
        kind = query.get("type")
        if kind == "video_with_episodes":
            # Without a search it lists what "video" does.
            kind = None if query.get("q") else "video"
            rows = [row for row in rows if row["type"] in ("movie", "series", "episode")]
        if query.get("source") == "favorites":
            rows = [row for row in rows if self._state(call, row["content_id"])["is_favorite"]]
        elif query.get("source", "query") != "query":
            raise _invalid("query.source", "unsupported", "the fake does not have this source")
        for wanted in self._watched_rules(query.get("groups")):
            rows = [row for row in rows if self._state(call, row["content_id"])["played"] is wanted]
        if kind == "video":
            rows = [row for row in rows if row["type"] in ("movie", "series")]
        elif kind:
            rows = [row for row in rows if row["type"] == kind]
        library_id = query.get("library_id")
        if library_id:
            rows = [
                row
                for row in rows
                if library_id in self.item_libraries.get(row["content_id"], set())
            ]
        text = (query.get("q") or "").strip().casefold()
        if text:
            rows = [row for row in rows if text in row["title"].casefold()]
        document: dict[str, Any] = {}
        sort = query.get("sort")
        if sort:
            name = sort.removeprefix("-")
            if name not in _SORT_FIELDS:
                raise _invalid("query.sort", "invalid_sort_field", "unknown sort field")
            member = _SORT_FIELDS[name]
            rows.sort(key=lambda row: _sort_key(row.get(member)), reverse=sort.startswith("-"))
            document["effective_sort"] = {
                "field": name,
                "order": "desc" if sort.startswith("-") else "asc",
            }
        document.update(self._page(call, rows))
        document["items"] = [
            {**row, "user_state": self._state(call, row["content_id"])} for row in document["items"]
        ]
        document["total"] = len(rows)
        document["total_exact"] = not call.flag("skip_total")
        document["window_cursor"] = _encode_cursor(0)
        return document

    @staticmethod
    def _watched_rules(groups: str | None) -> list[bool]:
        """What the rule groups of a query ask. The fake knows one rule."""
        wanted: list[bool] = []
        for group in json.loads(groups) if groups else ():
            for rule in group["rules"]:
                if rule["field"] != "watched" or rule["op"] != "is":
                    raise _invalid("query.groups", "invalid_value", "unknown rule")
                wanted.append(rule["value"])
        return wanted

    def _item(self, content_id: str) -> dict[str, Any]:
        item = self.items.get(content_id)
        if item is None:
            raise _Problem(404, "not_found", "No such item.")
        return item

    @_operation(
        "GET",
        "/catalog/items/{id}",
        scopes=("catalog:read",),
        profile="required",
        query=("library_id", "file_id", *_IMAGE_QUERY),
    )
    def _get_catalog_item(self, call: _Call) -> Any:
        item = self._item(call.params["id"])
        return {
            "cast": [],
            "crew": [],
            "ratings": [],
            "subtitles": [],
            "versions": [],
            **item,
            "user_state": self._state(call, item["content_id"]),
        }

    @_operation(
        "GET",
        "/home/sections",
        scopes=("catalog:read",),
        profile="required",
        query=("item_limit", *_IMAGE_QUERY),
    )
    def _list_home_sections(self, call: _Call) -> Any:
        limit = call.number("item_limit", 20, 1, 200)
        return {
            "sections": [
                {**section, "items": section["items"][:limit], "item_limit": limit}
                for section in self.home
            ]
        }

    def _layout(self, sections: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        left_out = ("items", "total_count")
        return [
            {name: value for name, value in section.items() if name not in left_out}
            for section in sections
        ]

    def _section(self, call: _Call, sections: Iterable[dict[str, Any]], name: str) -> Any:
        section = next((row for row in sections if row["id"] == call.params[name]), None)
        if section is None:
            raise _Problem(404, "not_found", "No such section.")
        cards = [
            {**_listed(card), "user_state": self._state(call, card["content_id"])}
            for card in section["items"]
        ]
        return {**section, "items": cards}

    @_operation(
        "GET",
        "/home/layout",
        scopes=("catalog:read",),
        profile="required",
        query=("include_items", "item_limit", *_IMAGE_QUERY),
    )
    def _get_home_layout(self, call: _Call) -> Any:
        return {"sections": self._layout(self.home), "included_sections": []}

    @_operation(
        "GET",
        "/home/sections/{id}/items",
        scopes=("catalog:read",),
        profile="required",
        query=("item_limit", *_IMAGE_QUERY),
    )
    def _get_home_section(self, call: _Call) -> Any:
        return self._section(call, self.home, "id")

    @_operation("GET", "/library/{id}/layout", scopes=("catalog:read",), profile="required")
    def _get_library_layout(self, call: _Call) -> Any:
        return {"sections": self._layout(self.library_pages.get(call.params["id"], []))}

    @_operation(
        "GET",
        "/library/{id}/sections/{section_id}/items",
        scopes=("catalog:read",),
        profile="required",
        query=_IMAGE_QUERY,
    )
    def _get_library_section(self, call: _Call) -> Any:
        return self._section(call, self.library_pages.get(call.params["id"], []), "section_id")

    @_operation(
        "GET",
        "/catalog/series/{id}/seasons",
        scopes=("catalog:read",),
        profile="required",
        query=("library_id", "include_artwork", *_IMAGE_QUERY),
    )
    def _list_seasons(self, call: _Call) -> Any:
        return {"items": self.seasons.get(self._item(call.params["id"])["content_id"], [])}

    @_operation(
        "GET",
        "/catalog/series/{id}/seasons/{num}/episodes",
        scopes=("catalog:read",),
        profile="required",
        query=("library_id", *_IMAGE_QUERY),
    )
    def _list_season_episodes(self, call: _Call) -> Any:
        rows = self.episodes.get((call.params["id"], int(call.params["num"])))
        if rows is None:
            raise _Problem(404, "not_found", "No such season.")
        return {"items": rows}

    @_operation("GET", "/images/capabilities", scopes=ACCOUNT_SCOPES, profile="optional")
    def _get_image_features(self, call: _Call) -> Any:
        return self._feature(self.image_features)

    @_operation("GET", "/catalog/search/capabilities", scopes=("catalog:read",), profile="required")
    def _get_search_features(self, call: _Call) -> Any:
        return self._feature(self.search_features)

    @_operation(
        "GET",
        "/calendar",
        profile="required",
        query=("start", "end", "filter", "timezone", "library_id"),
    )
    def _get_calendar(self, call: _Call) -> Any:
        """Releases by local day. No scope admits a scoped key."""
        zone = self._zone(call, "timezone")
        first, last = self._day(call, "start"), self._day(call, "end")
        if first is None or last is None:
            missing = "start" if first is None else "end"
            raise _invalid(f"query.{missing}", "required", "expected a calendar date")
        if last < first:
            raise _invalid("query.end", "invalid", "end must not be before start")
        if last - first > timedelta(days=30):
            raise _invalid("query.end", "invalid", "the window cannot exceed 31 days")
        personal = call.request.query.get("filter") == "following"
        profile_id = (call.profile or {})["id"]
        days: dict[str, list[dict[str, Any]]] = {}
        for row in self.releases:
            followers = row["followed_by"]
            if personal and followers is not None and profile_id not in followers:
                continue
            day = row["air_date"]
            if row.get("air_at"):
                moment = datetime.fromisoformat(row["air_at"].replace("Z", "+00:00"))
                day = moment.astimezone(zone).date().isoformat()
            if first.isoformat() <= day <= last.isoformat():
                item = {name: value for name, value in row.items() if name != "followed_by"}
                days.setdefault(day, []).append({**item, "local_air_date": day})
        return {"events": [{"date": day, "items": days[day]} for day in sorted(days)]}

    def _mark(self, call: _Call, marks: set[tuple[str, str, str]], *, add: bool) -> None:
        item = self._item(call.params["id"])
        who = ((call.user or {})["id"], (call.profile or {})["id"], item["content_id"])
        if add:
            marks.add(who)
        else:
            marks.discard(who)

    @_operation("POST", "/watched/{id}", scopes=("watch:write",), profile="required")
    def _mark_watched(self, call: _Call) -> None:
        self._mark(call, self.watched, add=True)

    @_operation("DELETE", "/watched/{id}", scopes=("watch:write",), profile="required")
    def _unmark_watched(self, call: _Call) -> None:
        self._mark(call, self.watched, add=False)

    @_operation("PUT", "/favorites/{id}", scopes=("watch:write",), profile="required")
    def _add_favorite(self, call: _Call) -> None:
        self._mark(call, self.favorites, add=True)

    @_operation("DELETE", "/favorites/{id}", scopes=("watch:write",), profile="required")
    def _delete_favorite(self, call: _Call) -> None:
        self._mark(call, self.favorites, add=False)


async def lifecycle(
    silo: FakeSilo, event: str, session: dict[str, Any], **data: Any
) -> dict[str, Any]:
    """Announce a change of a session on the socket, as the server does.

    ``event`` is ``started``, ``paused``, ``resumed`` or ``stopped``. The row
    follows, so a later read of the list says the same.
    """
    # The fake numbers its own changes from the same counter, so whichever comes
    # later has the higher sequence.
    sequence = next(silo._ids)
    session["lifecycle_seq"] = sequence
    session["is_paused"] = event == "paused"
    if event == "stopped":
        silo.end_session(session["session_id"])
        body = {"session_id": session["session_id"], "seq": sequence, "state": "stopped", **data}
    else:
        body = {
            "session_id": session["session_id"],
            "seq": sequence,
            "state": "paused" if event == "paused" else "playing",
            "session": dict(session),
            **data,
        }
    return await silo.emit("sessions", f"session.{event}", body)


__all__ = [
    "ACCOUNT_SCOPES",
    "API_PREFIX",
    "CLOSE_ACCESS_CHANGED",
    "CLOSE_AUTHORITY_UNAVAILABLE",
    "CLOSE_CREDENTIAL_INVALID",
    "CLOSE_LIFETIME_ENDED",
    "CLOSE_POLICY_VIOLATION",
    "CONTROL",
    "EVENTS_PROTOCOL",
    "EVENT_SCOPE_CHANNELS",
    "KNOWN_SCOPES",
    "MONITOR",
    "MONITOR_CHANNELS",
    "MONITOR_SCOPES",
    "PROBLEM_BASE",
    "FakeKey",
    "FakeSilo",
    "FakeSocket",
    "Fault",
    "RecordedRequest",
    "lifecycle",
    "timestamp",
]
