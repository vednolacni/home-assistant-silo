"""Asynchronous client for the Silo server's native API (v2).

This module does not import Home Assistant, so it can be tested on its own.
Every identifier in the native API is a JSON string, errors are
``application/problem+json`` documents, and undeclared query parameters are
refused, so each method sends only what its operation declares.
"""

from __future__ import annotations

from asyncio import sleep as _sleep
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
import logging
import time
from typing import Any, Final
from urllib.parse import quote
import uuid

import aiohttp
from yarl import URL

_LOGGER = logging.getLogger(__name__)

API_PREFIX: Final = "/api/v2"
DEFAULT_TIMEOUT: Final = 15.0
PAGE_LIMIT: Final = 200
MAX_PAGES: Final = 100
HEADER_PROFILE: Final = "X-Profile-Id"
HEADER_LATEST_SEQUENCE: Final = "X-Silo-Latest-Sequence"
EVENTS_PROTOCOL: Final = "silo.events.v2"
EVENTS_HEARTBEAT: Final = 30.0
MAX_IMAGE_BYTES: Final = 16 * 1024 * 1024
#: Ids asked for in one catalog listing. Keeps the query string short.
MAX_CATALOG_IDS: Final = 50

#: A throttled request is repeated when the server asks for at most this wait.
RATE_LIMIT_MAX_WAIT: Final = 5
#: Wait after a 429 that does not say how long.
RATE_LIMIT_DEFAULT_WAIT: Final = 1
RATE_LIMIT_RETRIES: Final = 3

_REDIRECTS: Final = frozenset({301, 302, 303, 307, 308})

#: Sequenced session commands. Terminate has its own contract.
COMMAND_ACTIONS: Final = ("pause", "resume", "stop", "message")
MAX_DEADLINE_MS: Final = 10000
#: What an administrator can decide about a media request.
REQUEST_DECISIONS: Final = ("approve", "decline")


class SiloError(Exception):
    """Base class for every error this client raises."""


class SiloConnectionError(SiloError):
    """The server could not be reached, or its answer could not be read.

    The text is shown to every user of Home Assistant and written to its log,
    so it never holds an address. The details are logged at debug level.
    """


class SiloTimeoutError(SiloConnectionError):
    """The server took too long. The operation may still have been carried out."""


class SiloResponseError(SiloConnectionError):
    """Something answered, but not with the JSON a Silo server sends."""


class SiloRedirectError(SiloConnectionError):
    """The server sent the request elsewhere. The client never follows."""

    def __init__(self, message: str, location: str | None = None) -> None:
        """Keep the target as an absolute address, when the answer named one."""
        self.location = location
        super().__init__(message)


class SiloApiError(SiloError):
    """The server answered with an error status."""

    def __init__(
        self,
        status: int,
        *,
        code: str | None = None,
        title: str | None = None,
        detail: str | None = None,
        retry_after: int | None = None,
        latest_sequence: int | None = None,
    ) -> None:
        """Keep the parts of the problem document callers act on."""
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.retry_after = retry_after
        self.latest_sequence = latest_sequence
        parts = [f"HTTP {status}"]
        if code:
            parts.append(code)
        text = detail or title
        if text:
            parts.append(text)
        super().__init__(": ".join(parts))


class SiloAuthError(SiloApiError):
    """The credential is missing, unknown or revoked (401)."""


class SiloPermissionError(SiloApiError):
    """The credential may not use this operation (403)."""


class SiloNotFoundError(SiloApiError):
    """The resource or the operation does not exist on this server (404)."""


class SiloConflictError(SiloApiError):
    """The request conflicts with the current state (409)."""


class SiloRateLimitError(SiloApiError):
    """Too many requests (429)."""


class SiloUnavailableError(SiloApiError):
    """The server failed, or a dependency is down (5xx except 501, and 408).

    It says nothing about what the credential may do.
    """


_ERRORS_BY_STATUS: Final[dict[int, type[SiloApiError]]] = {
    401: SiloAuthError,
    403: SiloPermissionError,
    404: SiloNotFoundError,
    408: SiloUnavailableError,
    409: SiloConflictError,
    429: SiloRateLimitError,
    # This server build does not have the feature: a lasting answer, no outage.
    501: SiloApiError,
}


def normalize_url(url: str) -> str:
    """Return a server base URL without trailing slash, query or API suffix.

    A reverse-proxy sub-path such as ``https://example.org/silo`` is kept.
    """
    value = url.strip()
    if not value:
        raise ValueError("the URL is empty")
    if "://" not in value:
        value = f"http://{value}"
    # Without the address: the text of this error is shown and logged. yarl's own
    # may quote it, so that one stays out of the traceback, too.
    unsupported = "unsupported URL: it is no http or https address with a host"
    try:
        parsed = URL(value)
        host, port = parsed.raw_host, parsed.explicit_port
    except ValueError:
        raise ValueError(unsupported) from None
    if parsed.scheme not in ("http", "https") or not host:
        raise ValueError(unsupported)
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port else host
    path = parsed.raw_path.rstrip("/")
    if path.endswith(API_PREFIX):
        path = path[: -len(API_PREFIX)]
    return f"{parsed.scheme}://{netloc}{path}"


def _query(params: Mapping[str, Any] | None) -> list[tuple[str, str]] | None:
    """Encode query parameters the way the API expects them."""
    if not params:
        return None
    out: list[tuple[str, str]] = []
    for key, value in params.items():
        if value is None:
            continue
        values = value if isinstance(value, (list, tuple, set, frozenset)) else (value,)
        for item in values:
            if isinstance(item, bool):
                out.append((key, "true" if item else "false"))
            else:
                out.append((key, str(item)))
    return out or None


def _header_int(headers: Mapping[str, str], name: str) -> int | None:
    raw = headers.get(name)
    if raw is None:
        return None
    try:
        return int(raw.strip())
    except ValueError:
        return None


async def _error_from_response(response: aiohttp.ClientResponse) -> SiloApiError:
    """Build the matching error for a non-2xx answer."""
    code = title = detail = None
    try:
        payload = await response.json(content_type=None)
    except (aiohttp.ClientError, ValueError, UnicodeDecodeError):
        payload = None
    if isinstance(payload, dict):
        problem_type = payload.get("type")
        if isinstance(problem_type, str) and problem_type:
            code = problem_type.rstrip("/").rsplit("/", 1)[-1] or None
        if isinstance(payload.get("code"), str):
            code = payload["code"]
        title = payload.get("title") if isinstance(payload.get("title"), str) else None
        detail = payload.get("detail") if isinstance(payload.get("detail"), str) else None
    status = response.status
    error_class = _ERRORS_BY_STATUS.get(status)
    if error_class is None:
        error_class = SiloUnavailableError if status >= 500 else SiloApiError
    return error_class(
        status,
        code=code,
        title=title,
        detail=detail,
        retry_after=_header_int(response.headers, "Retry-After"),
        latest_sequence=_header_int(response.headers, HEADER_LATEST_SEQUENCE),
    )


def _redirect_error(method: str, path: str, response: aiohttp.ClientResponse) -> SiloRedirectError:
    """Build the error for an answer that points at another address."""
    location = response.headers.get("Location")
    if not location:
        return SiloRedirectError(f"{method} {path} was redirected without a target")
    try:
        target = response.url.join(URL(location))
        # A login proxy puts state into the query, which no log needs. A target
        # without a host, such as a mail address, is refused here.
        shown = target.with_user(None).with_query(None).with_fragment(None)
    except ValueError:
        return SiloRedirectError(f"{method} {path} was redirected to a malformed address", location)
    _LOGGER.debug("%s %s was redirected to %s", method, path, shown)
    return SiloRedirectError(f"{method} {path} was redirected to another address", str(target))


def _connection_error(request: str, err: Exception, *, signed: bool = False) -> SiloConnectionError:
    """Build the error for a request that was not answered.

    The library's own text names the host, or a signed link to artwork. Raise
    the result ``from None``: a traceback in the log would quote that text. For
    a ``signed`` link the debug log does not quote it either, because the link
    opens the picture without a key.
    """
    text = "" if signed else str(err)
    _LOGGER.debug("%s failed: %s", request, text or type(err).__name__)
    if isinstance(err, TimeoutError):
        return SiloTimeoutError(f"{request} timed out")
    return SiloConnectionError(f"{request} failed: {type(err).__name__}")


class SiloClient:
    """One credential talking to one Silo server."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        api_key: str | None,
        *,
        verify_ssl: bool = True,
        user_agent: str = "Silomatic",
    ) -> None:
        """Bind an aiohttp session, a base URL and an API key."""
        self._session = session
        self._base = normalize_url(url)
        self._api_key = api_key
        self._verify_ssl = verify_ssl
        self._user_agent = user_agent
        # Last command sequence allocated per playback session.
        self._sequences: dict[str, int] = {}

    @property
    def url(self) -> str:
        """Base URL of the server, without the API prefix."""
        return self._base

    # ------------------------------------------------------------------ core

    def absolute_url(self, reference: str | None) -> str | None:
        """Resolve a URI reference the API returned against this server.

        Artwork links are short-lived and usually relative. Behind a
        reverse-proxy sub-path the server-relative form may lack the prefix,
        which is added here.
        """
        if not reference:
            return None
        if reference.startswith(("http://", "https://")):
            return reference
        base = URL(self._base)
        prefix = base.raw_path.rstrip("/")
        if reference.startswith("/"):
            if prefix and not reference.startswith(f"{prefix}/"):
                reference = f"{prefix}{reference}"
            return f"{base.scheme}://{base.raw_authority}{reference}"
        return f"{self._base}/{reference}"

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        profile_id: str | None = None,
        if_match: str | None = None,
        authenticated: bool = True,
        request_timeout: float = DEFAULT_TIMEOUT,
    ) -> Any:
        """Call one operation and return its decoded JSON body, or None.

        A redirect is an error, never followed: the key goes only to the
        address this client was given. A short rate limit is waited out. That
        is safe for every method, because the limiter refuses a request before
        the operation runs.
        """
        headers = {"Accept": "application/json", "User-Agent": self._user_agent}
        if authenticated:
            if not self._api_key:
                raise SiloAuthError(401, code="unauthorized", detail="No API key configured")
            headers["Authorization"] = f"Bearer {self._api_key}"
        if profile_id:
            headers[HEADER_PROFILE] = profile_id
        if if_match:
            headers["If-Match"] = if_match
        kwargs: dict[str, Any] = {
            "headers": headers,
            "timeout": aiohttp.ClientTimeout(total=request_timeout),
            "allow_redirects": False,
        }
        query = _query(params)
        if query:
            kwargs["params"] = query
        if json is not None:
            kwargs["json"] = json
        if not self._verify_ssl:
            kwargs["ssl"] = False
        retries = 0
        while True:
            try:
                return await self._send(method, path, kwargs)
            except SiloRateLimitError as err:
                wait = RATE_LIMIT_DEFAULT_WAIT if err.retry_after is None else err.retry_after
                if retries >= RATE_LIMIT_RETRIES or wait > RATE_LIMIT_MAX_WAIT:
                    raise
            retries += 1
            await _sleep(max(0, wait))

    async def _send(self, method: str, path: str, kwargs: Mapping[str, Any]) -> Any:
        """Send one prepared request and decode the answer."""
        url = f"{self._base}{API_PREFIX}{path}"
        try:
            async with self._session.request(method, url, **kwargs) as response:
                if response.status == 204:
                    return None
                if 200 <= response.status < 300:
                    body = await response.read()
                    if not body:
                        return None
                    return await response.json(content_type=None)
                if response.status in _REDIRECTS:
                    raise _redirect_error(method, path, response)
                raise await _error_from_response(response)
        except SiloError:
            raise
        except (aiohttp.ClientError, TimeoutError, OSError) as err:
            raise _connection_error(f"{method} {path}", err) from None
        except ValueError as err:
            raise SiloResponseError(f"{method} {path} did not answer with JSON") from err

    async def items(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        profile_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Read the ``items`` of an operation that does not page."""
        data = await self.request("GET", path, params=params, profile_id=profile_id)
        return _items(data)

    async def paged(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        profile_id: str | None = None,
        max_items: int | None = None,
    ) -> list[dict[str, Any]]:
        """Read every page of an operation that declares ``limit`` and ``cursor``."""
        collected: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            query: dict[str, Any] = dict(params or {})
            query["limit"] = PAGE_LIMIT
            if cursor:
                query["cursor"] = cursor
            data = await self.request("GET", path, params=query, profile_id=profile_id)
            collected.extend(_items(data))
            page = data.get("page") if isinstance(data, dict) else None
            cursor = page.get("next_cursor") if isinstance(page, dict) else None
            if not cursor or not page.get("has_more"):
                break
            if max_items is not None and len(collected) >= max_items:
                break
        return collected

    # ---------------------------------------------------------------- system

    async def system_info(self) -> dict[str, Any]:
        """Server version and contract identity. Needs no credential."""
        return _mapping(await self.request("GET", "/system/info", authenticated=False))

    async def server_identity(self) -> dict[str, Any]:
        """Stable server id. Needs no credential."""
        return _mapping(await self.request("GET", "/system/identity", authenticated=False))

    # --------------------------------------------------------------- account

    async def account(self) -> dict[str, Any]:
        """The login account that owns the key."""
        return _mapping(await self.request("GET", "/account/me"))

    async def profiles(self) -> list[dict[str, Any]]:
        """Household profiles of the key's account."""
        return await self.items("/profiles")

    async def create_admin_api_key(self, label: str, scopes: Iterable[str]) -> dict[str, Any]:
        """Create a scoped key. Only an unscoped administrator key may do this."""
        body = {"label": label, "scopes": list(scopes)}
        return _mapping(await self.request("POST", "/admin/api-keys", json=body))

    async def delete_admin_api_key(self, key_id: str) -> None:
        """Delete a key. Only an unscoped administrator key may do this."""
        # The operation is guarded: without If-Match the server answers 428.
        # "*" deletes the key whatever its current state.
        path = f"/admin/api-keys/{quote(key_id, safe='')}"
        await self.request("DELETE", path, if_match="*")

    # --------------------------------------------------------------- artwork

    async def fetch_image(self, reference: str | None) -> tuple[bytes, str] | None:
        """Download artwork the API linked to, as ``(bytes, content type)``.

        Artwork links carry their own signature, so the key is not sent: a
        link that points at another host must never receive it.
        """
        url = self.absolute_url(reference)
        if url is None:
            return None
        kwargs: dict[str, Any] = {
            "headers": {"User-Agent": self._user_agent},
            "timeout": aiohttp.ClientTimeout(total=DEFAULT_TIMEOUT),
        }
        if not self._verify_ssl:
            kwargs["ssl"] = False
        try:
            async with self._session.get(url, **kwargs) as response:
                if response.status != 200:
                    raise await _error_from_response(response)
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.content.iter_chunked(65536):
                    size += len(chunk)
                    if size > MAX_IMAGE_BYTES:
                        raise SiloResponseError("the image is too large")
                    chunks.append(chunk)
                content_type = response.headers.get("Content-Type", "").split(";")[0].strip()
                return b"".join(chunks), content_type or "image/jpeg"
        except SiloError:
            raise
        except (aiohttp.ClientError, TimeoutError, OSError) as err:
            raise _connection_error("downloading artwork", err, signed=True) from None

    # -------------------------------------------------------------- sessions

    async def sessions(self) -> list[dict[str, Any]]:
        """Every live playback session on the server."""
        return await self.paged("/admin/sessions")

    async def sessions_capabilities(self) -> dict[str, Any]:
        """Which session features and row fields this server supports."""
        return _mapping(await self.request("GET", "/admin/sessions/capabilities"))

    async def command_capabilities(self) -> dict[str, Any]:
        """Whether sequenced session commands can be dispatched."""
        return _mapping(await self.request("GET", "/admin/sessions/command-capabilities"))

    def _allocate_sequence(self, session_id: str) -> int:
        """Return a sequence above every one used for this session so far."""
        sequence = max(int(time.time() * 1000), self._sequences.get(session_id, 0) + 1)
        self._sequences[session_id] = sequence
        return sequence

    def forget_session(self, session_id: str) -> None:
        """Drop command bookkeeping of a session that ended."""
        self._sequences.pop(session_id, None)

    async def session_command(
        self,
        session_id: str,
        action: str,
        *,
        message: str | None = None,
        title: str | None = None,
        reason: str | None = None,
        deadline_ms: int | None = None,
    ) -> dict[str, Any]:
        """Pause, resume, stop or message a live session.

        The server applies a command identity once. A stale sequence is
        refused with the latest applied one, above which a new identity is
        issued. An unknown outcome (no answer or a 5xx) replays the same
        identity, which the server answers from its ledger.

        A new identity is issued only for a first transmission that no later
        command of this client overtook. Otherwise the refusal means that
        something newer was applied, and repeating the old command would
        revert it.
        """
        if action not in COMMAND_ACTIONS:
            raise ValueError(f"unknown session command: {action}")
        payload: dict[str, Any] = {}
        if action == "message":
            if not message:
                raise ValueError("a message command needs text")
            payload["message"] = message
            if title:
                payload["title"] = title
        elif deadline_ms is not None:
            payload["deadline_ms"] = max(1, min(int(deadline_ms), MAX_DEADLINE_MS))
        if reason:
            payload["reason"] = reason
        path = f"/admin/sessions/{quote(session_id, safe='')}/{action}"

        def identity() -> dict[str, Any]:
            return {
                **payload,
                "command_id": str(uuid.uuid4()),
                "sequence": self._allocate_sequence(session_id),
            }

        body = identity()
        raised_floor = False
        replayed = False
        while True:
            try:
                return _mapping(await self.request("POST", path, json=body))
            except SiloConflictError as err:
                overtaken = self._sequences.get(session_id) != body["sequence"]
                if err.latest_sequence is None or raised_floor or replayed or overtaken:
                    raise
                raised_floor = True
                self._sequences[session_id] = max(
                    self._sequences.get(session_id, 0), err.latest_sequence
                )
                body = identity()
            except SiloRedirectError:
                # Nothing was applied, and the replay would meet the same answer.
                raise
            except (SiloUnavailableError, SiloConnectionError):
                if replayed:
                    raise
                replayed = True

    async def terminate_session(
        self, session_id: str, *, reason: str | None = None
    ) -> dict[str, Any]:
        """Revoke a session's authority, then tell its player.

        A 5xx can follow a revocation that did complete. Repeating it is safe
        and converges on the same outcome, so it is sent once more.
        """
        body = {"reason": reason} if reason else {}
        path = f"/admin/sessions/{quote(session_id, safe='')}/terminate"
        try:
            return _mapping(await self.request("POST", path, json=body))
        except SiloUnavailableError:
            return _mapping(await self.request("POST", path, json=body))

    async def playback_history_entry(self, session_id: str) -> dict[str, Any]:
        """Record of a playback that ended. ``SiloNotFoundError`` until there is one."""
        path = f"/admin/playback-history/{quote(session_id, safe='')}"
        return _mapping(await self.request("GET", path))

    # ---------------------------------------------------------------- events

    async def events_capabilities(self) -> dict[str, Any]:
        """Realtime channels and limits for this credential."""
        return _mapping(await self.request("GET", "/events/capabilities"))

    async def events_ticket(self, *, profile_id: str | None = None) -> dict[str, Any]:
        """Mint a single-use ticket for one events socket handshake."""
        return _mapping(await self.request("POST", "/events/ws-ticket", profile_id=profile_id))

    def events_socket_url(self, channels: Iterable[str]) -> str:
        """Address of the events socket with a declared channel selection."""
        base = URL(self._base)
        scheme = "wss" if base.scheme == "https" else "ws"
        selection = quote(",".join(channels), safe=",")
        path = f"{base.raw_path.rstrip('/')}{API_PREFIX}/events/ws"
        return f"{scheme}://{base.raw_authority}{path}?channels={selection}"

    def connect_events(self, ticket: str, channels: Iterable[str]) -> Any:
        """Open the events socket. Use the result as an async context manager.

        The ticket travels as a subprotocol, never in the URL.
        """
        kwargs: dict[str, Any] = {
            "protocols": (EVENTS_PROTOCOL, f"silo.ticket.{ticket}"),
            "heartbeat": EVENTS_HEARTBEAT,
            "headers": {"User-Agent": self._user_agent},
        }
        if not self._verify_ssl:
            kwargs["ssl"] = False
        return self._session.ws_connect(self.events_socket_url(channels), **kwargs)

    # ----------------------------------------------------------- admin reads

    async def admin_users(self) -> list[dict[str, Any]]:
        """Login accounts on the server."""
        return await self.paged("/admin/users")

    async def admin_user_profiles(self, user_id: str) -> list[dict[str, Any]]:
        """Household profiles of one login account."""
        return await self.items(f"/admin/users/{quote(user_id, safe='')}/profiles")

    async def admin_devices(self) -> list[dict[str, Any]]:
        """Devices that registered with the server."""
        return await self.paged("/admin/devices")

    async def server_status(self) -> dict[str, Any]:
        """Restart state and dependency health."""
        return _mapping(await self.request("GET", "/admin/server/status"))

    async def system_resources(self) -> dict[str, Any]:
        """Last CPU, memory, disk and GPU sample of the API host."""
        return _mapping(await self.request("GET", "/admin/system/resources"))

    async def request_counts(self) -> dict[str, Any]:
        """Media request queue counters."""
        return _mapping(await self.request("GET", "/admin/requests/counts"))

    async def admin_requests(self, **params: Any) -> dict[str, Any]:
        """One page of the media requests, the newest first."""
        return _mapping(await self.request("GET", "/admin/requests", params=params))

    async def decide_request(
        self, request_id: str, action: str, *, reason: str | None = None
    ) -> dict[str, Any]:
        """Approve or decline a media request. Needs an unscoped administrator key.

        It is sent once: the server does not call it safe to repeat.
        """
        if action not in REQUEST_DECISIONS:
            raise ValueError(f"unknown decision: {action}")
        path = f"/admin/requests/{quote(request_id, safe='')}/{action}"
        body = {"reason": reason} if reason else {}
        return _mapping(await self.request("POST", path, json=body))

    async def issue_counts(self) -> dict[str, Any]:
        """How many problem reports of viewers are open, resolved and dismissed."""
        return _mapping(await self.request("GET", "/admin/issues/counts"))

    async def backups(self) -> dict[str, Any]:
        """The server's backups and their state. Needs an unscoped administrator key."""
        return _mapping(await self.request("GET", "/admin/backups"))

    async def start_backup(self) -> dict[str, Any]:
        """Start a backup. ``SiloConflictError`` while another one is running."""
        return _mapping(await self.request("POST", "/admin/backups"))

    async def insights_capabilities(self) -> dict[str, Any]:
        """Whether the server keeps viewing statistics and this key may read them."""
        return _mapping(await self.request("GET", "/admin/insights/capabilities"))

    async def people_insights(
        self, day: date, timezone: str, *, limit: int, offset: int = 0
    ) -> dict[str, Any]:
        """What every account and profile watched on one day of a time zone."""
        params = {
            "range": "custom",
            "from_date": day.isoformat(),
            "to_date": day.isoformat(),
            "tz": timezone,
            "limit": limit,
            "offset": offset,
        }
        return _mapping(await self.request("GET", "/admin/insights/people", params=params))

    async def admin_stats(self) -> dict[str, Any]:
        """Dashboard totals. Needs an unscoped administrator key."""
        return _mapping(await self.request("GET", "/admin/stats"))

    # ------------------------------------------------------------- libraries

    async def libraries(self) -> list[dict[str, Any]]:
        """Every library with its settings. Needs an unscoped administrator key."""
        return await self.items("/libraries")

    async def user_libraries(self, profile_id: str | None) -> list[dict[str, Any]]:
        """Enabled libraries the account or profile can see."""
        return await self.items("/user/libraries", profile_id=profile_id)

    async def scan_capabilities(self) -> dict[str, Any]:
        """Whether this credential may start library scans."""
        return _mapping(await self.request("GET", "/scan/capabilities"))

    async def start_scan(self, library_id: str) -> dict[str, Any]:
        """Queue a scan of one library."""
        return _mapping(await self.request("POST", "/scan", json={"library_id": library_id}))

    async def refresh_metadata(self, library_id: str, *, mode: str = "quick") -> dict[str, Any]:
        """Queue a metadata refresh of one library and return its job."""
        path = f"/libraries/{quote(library_id, safe='')}/refresh-metadata"
        return _mapping(await self.request("POST", path, json={"mode": mode}))

    async def library_job(self, job_id: str) -> dict[str, Any]:
        """State of a job an earlier request queued."""
        return _mapping(await self.request("GET", f"/library-jobs/{quote(job_id, safe='')}"))

    # --------------------------------------------------------------- catalog

    async def admin_catalog_items(self, content_ids: Sequence[str]) -> list[dict[str, Any]]:
        """Movies, series and episodes among ``content_ids`` that enabled libraries hold.

        An id the server does not hold is absent from the answer.
        """
        ids = list(dict.fromkeys(content_ids))
        if len(ids) > MAX_CATALOG_IDS:
            raise ValueError(f"at most {MAX_CATALOG_IDS} catalog ids can be read at once")
        if not ids:
            # Without the parameter the server would list its whole catalog.
            return []
        return await self.paged(
            "/admin/catalog/items", params={"content_ids": ids}, max_items=len(ids)
        )

    async def catalog(self, profile_id: str, **params: Any) -> dict[str, Any]:
        """One page of the catalog as the profile sees it."""
        return _mapping(await self.request("GET", "/catalog", params=params, profile_id=profile_id))

    async def catalog_item(self, profile_id: str, content_id: str, **params: Any) -> dict[str, Any]:
        """Detail of one catalog item with the profile's state."""
        path = f"/catalog/items/{quote(content_id, safe='')}"
        return _mapping(await self.request("GET", path, params=params, profile_id=profile_id))

    async def release_calendar(
        self, profile_id: str, start: date, end: date, timezone: str
    ) -> dict[str, Any]:
        """What comes out among the titles a profile follows. Needs an unscoped key.

        Both days are included, and there are at most 31 of them.
        """
        params = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "filter": "following",
            "timezone": timezone,
        }
        return _mapping(
            await self.request("GET", "/calendar", params=params, profile_id=profile_id)
        )

    async def home_sections(self, profile_id: str, **params: Any) -> list[dict[str, Any]]:
        """Home rows (Continue Watching, Next Up, ...) with their cards."""
        data = await self.request("GET", "/home/sections", params=params, profile_id=profile_id)
        sections = data.get("sections") if isinstance(data, dict) else None
        return [section for section in sections or [] if isinstance(section, dict)]

    async def home_layout(self, profile_id: str) -> list[dict[str, Any]]:
        """Home rows without their cards, which spares the server the work."""
        data = await self.request("GET", "/home/layout", profile_id=profile_id)
        return _rows(data, "sections")

    async def home_section_items(
        self, profile_id: str, section_id: str, **params: Any
    ) -> dict[str, Any]:
        """One Home row with every card it holds."""
        path = f"/home/sections/{quote(section_id, safe='')}/items"
        return _mapping(await self.request("GET", path, params=params, profile_id=profile_id))

    async def library_layout(self, profile_id: str, library_id: str) -> list[dict[str, Any]]:
        """Rows of a library's page without their cards."""
        path = f"/library/{quote(library_id, safe='')}/layout"
        return _rows(await self.request("GET", path, profile_id=profile_id), "sections")

    async def library_section_items(
        self, profile_id: str, library_id: str, section_id: str, **params: Any
    ) -> dict[str, Any]:
        """One row of a library's page with every card it holds."""
        path = f"/library/{quote(library_id, safe='')}/sections/{quote(section_id, safe='')}/items"
        return _mapping(await self.request("GET", path, params=params, profile_id=profile_id))

    async def series_seasons(
        self, profile_id: str, series_id: str, **params: Any
    ) -> list[dict[str, Any]]:
        """Seasons of a series with the profile's progress."""
        path = f"/catalog/series/{quote(series_id, safe='')}/seasons"
        return await self.items(path, params=params, profile_id=profile_id)

    async def season_episodes(
        self, profile_id: str, series_id: str, season_number: int, **params: Any
    ) -> list[dict[str, Any]]:
        """Episodes of one season with the profile's progress. Season 0 holds specials."""
        path = f"/catalog/series/{quote(series_id, safe='')}/seasons/{int(season_number)}/episodes"
        return await self.items(path, params=params, profile_id=profile_id)

    async def image_capabilities(self, profile_id: str | None = None) -> dict[str, Any]:
        """Which picture sizes a read may ask for, and by which parameters."""
        return _mapping(await self.request("GET", "/images/capabilities", profile_id=profile_id))

    async def search_capabilities(self, profile_id: str) -> dict[str, Any]:
        """What the catalog search understands."""
        path = "/catalog/search/capabilities"
        return _mapping(await self.request("GET", path, profile_id=profile_id))

    async def set_watched(self, profile_id: str, content_id: str, watched: bool) -> None:
        """Mark an item, season or series watched or unwatched."""
        method = "POST" if watched else "DELETE"
        path = f"/watched/{quote(content_id, safe='')}"
        await self.request(method, path, profile_id=profile_id)

    async def set_favorite(self, profile_id: str, content_id: str, favorite: bool) -> None:
        """Add an item to the profile's favorites, or remove it."""
        method = "PUT" if favorite else "DELETE"
        path = f"/favorites/{quote(content_id, safe='')}"
        await self.request(method, path, profile_id=profile_id)


def _mapping(data: Any) -> dict[str, Any]:
    return data if isinstance(data, dict) else {}


def _rows(data: Any, member: str) -> list[dict[str, Any]]:
    rows = data.get(member) if isinstance(data, dict) else None
    return [row for row in rows or [] if isinstance(row, dict)]


def _items(data: Any) -> list[dict[str, Any]]:
    items = data.get("items") if isinstance(data, dict) else None
    return [item for item in items or [] if isinstance(item, dict)]


__all__ = [
    "COMMAND_ACTIONS",
    "EVENTS_PROTOCOL",
    "MAX_CATALOG_IDS",
    "SiloApiError",
    "SiloAuthError",
    "SiloClient",
    "SiloConflictError",
    "SiloConnectionError",
    "SiloError",
    "SiloNotFoundError",
    "SiloPermissionError",
    "SiloRateLimitError",
    "SiloRedirectError",
    "SiloResponseError",
    "SiloTimeoutError",
    "SiloUnavailableError",
    "normalize_url",
]
