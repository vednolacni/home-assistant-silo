"""Tests of the HTTP client, against the fake Silo server."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import errno
import json
import logging
import sys
import traceback
from types import SimpleNamespace
from typing import Any, cast
import uuid

import aiohttp
import pytest

from custom_components.silomatic import api
from custom_components.silomatic.api import (
    SiloApiError,
    SiloAuthError,
    SiloClient,
    SiloConflictError,
    SiloConnectionError,
    SiloNotFoundError,
    SiloPermissionError,
    SiloRateLimitError,
    SiloRedirectError,
    SiloResponseError,
    SiloTimeoutError,
    SiloUnavailableError,
    normalize_url,
)
from tests.fake_silo import MONITOR, MONITOR_SCOPES, PROBLEM_BASE, FakeSilo

#: The instant the ``clock`` fixture freezes, and the sequence it stands for.
FROZEN = 1_700_000_000.0
FROZEN_MS = 1_700_000_000_000


def offline_client(url: str, api_key: str | None = None) -> SiloClient:
    """A client for the methods that only build addresses; it never sends anything."""
    return SiloClient(cast(aiohttp.ClientSession, None), url, api_key)


class SpySession:
    """Record the options of each call a client makes, then make the call."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Wrap a real session."""
        self._session = session
        self.options: list[dict[str, Any]] = []

    def request(self, method: str, url: str, **options: Any) -> Any:
        """Stand in for ``ClientSession.request``."""
        self.options.append(options)
        return self._session.request(method, url, **options)

    def get(self, url: str, **options: Any) -> Any:
        """Stand in for ``ClientSession.get``."""
        self.options.append(options)
        return self._session.get(url, **options)

    def ws_connect(self, url: str, **options: Any) -> Any:
        """Stand in for ``ClientSession.ws_connect``."""
        self.options.append(options)
        return self._session.ws_connect(url, **options)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Freeze the clock that numbers session commands. Change ``clock[0]`` to move it."""
    now = [FROZEN]
    monkeypatch.setattr(api, "time", SimpleNamespace(time=lambda: now[0]))
    return now


@pytest.fixture
def profile_id(silo: FakeSilo) -> str:
    """Id of the owner's profile."""
    return silo.profiles[silo.owner["id"]][0]["id"]


@pytest.fixture
def playing(silo: FakeSilo) -> str:
    """Id of a live session that can be controlled."""
    return silo.add_session(media_title="Granite Tide")["session_id"]


def without_identity(body: dict[str, Any]) -> dict[str, Any]:
    """The members of a command body other than its identity."""
    return {name: value for name, value in body.items() if name not in ("command_id", "sequence")}


# ---------------------------------------------------------------- normalize_url


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("example.org", "http://example.org"),
        ("192.0.2.10:8096", "http://192.0.2.10:8096"),
        (" https://Example.ORG/ ", "https://example.org"),
        ("HTTPS://example.org", "https://example.org"),
        ("https://example.org:8443", "https://example.org:8443"),
        # An explicit default port is kept as it was typed.
        ("https://example.org:443", "https://example.org:443"),
        ("https://example.org/silo/", "https://example.org/silo"),
        ("https://example.org/silo/api/v2", "https://example.org/silo"),
        ("https://example.org/silo/api/v2/", "https://example.org/silo"),
        ("http://example.org/api/v2?x=1#frag", "http://example.org"),
        # Only one API suffix is taken off, and only in the API's own spelling.
        ("example.org/api/v2/api/v2", "http://example.org/api/v2"),
        ("http://example.org/API/V2", "http://example.org/API/V2"),
        # Credentials in the address are dropped, not kept in the stored URL.
        ("http://user:secret@example.org:8096/x", "http://example.org:8096/x"),
        ("[2001:db8::1]:8096", "http://[2001:db8::1]:8096"),
        ("http://[::1]/silo", "http://[::1]/silo"),
    ],
)
def test_normalize_url(raw: str, expected: str) -> None:
    """A typed address becomes a base URL without slash, query or API suffix."""
    assert normalize_url(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "\n\t"])
def test_normalize_url_refuses_an_empty_address(raw: str) -> None:
    """Nothing but whitespace is not an address."""
    with pytest.raises(ValueError, match="the URL is empty"):
        normalize_url(raw)


@pytest.mark.parametrize(
    "raw", ["ftp://example.org", "ws://example.org", "file:///etc/hosts", "http://"]
)
def test_normalize_url_refuses_what_is_not_an_http_address(raw: str) -> None:
    """Another scheme, or no host, is refused by name."""
    with pytest.raises(ValueError, match="unsupported URL") as raised:
        normalize_url(raw)
    # The text is shown and logged, so it does not repeat the address.
    assert raw not in str(raised.value)


@pytest.mark.parametrize(
    "raw",
    [
        "http://example.org:port",
        "example.org:99999",
        # The library's own error quotes this host.
        "http://example\u2100.org",
        "http://[example.org",
    ],
)
def test_normalize_url_does_not_pass_on_the_error_of_the_library(raw: str) -> None:
    """A malformed address is refused like every other bad one, without its text."""
    with pytest.raises(ValueError, match="unsupported URL") as raised:
        normalize_url(raw)
    assert "example" not in "".join(traceback.format_exception(raised.value, chain=True, limit=0))


def test_client_keeps_the_normalized_url() -> None:
    """The client's ``url`` is the base URL, whatever form it was given in."""
    assert offline_client("Example.org:8096/silo/api/v2/").url == "http://example.org:8096/silo"


async def test_client_reaches_the_server_when_given_the_api_address(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str
) -> None:
    """An address that already ends in the API prefix does not double it."""
    client = SiloClient(http, f"{silo.url}/api/v2/", admin_key)

    account = await client.account()

    assert client.url == silo.url
    assert account["username"] == "marta"
    assert silo.requests[-1].raw_path == "/api/v2/account/me"


async def test_client_reaches_a_server_behind_a_sub_path(http: aiohttp.ClientSession) -> None:
    """A reverse-proxy sub-path stays in front of the API prefix."""
    async with FakeSilo(base_path="/silo") as proxied:
        client = SiloClient(http, proxied.url, proxied.add_key())

        account = await client.account()

        assert client.url.endswith("/silo")
        assert account["role"] == "admin"
        assert proxied.requests[-1].raw_path == "/silo/api/v2/account/me"


# ---------------------------------------------------------------------- headers


async def test_request_sends_the_key_the_accepted_type_and_the_user_agent(
    silo: FakeSilo, admin_client: SiloClient, admin_key: str
) -> None:
    """One read carries the bearer key and nothing it was not asked to carry."""
    await admin_client.account()

    (sent,) = silo.requests
    assert (sent.method, sent.path, sent.text) == ("GET", "/account/me", "")
    assert sent.headers["Authorization"] == f"Bearer {admin_key}"
    assert sent.headers["Accept"] == "application/json"
    assert sent.headers["User-Agent"] == "Silomatic"
    assert "X-Profile-Id" not in sent.headers
    assert "If-Match" not in sent.headers
    assert sent.query == {}


async def test_user_agent_is_the_one_the_client_was_given(
    silo: FakeSilo, make_client: Callable[..., SiloClient], admin_key: str
) -> None:
    """The integration names itself in every request."""
    await make_client(admin_key, user_agent="Silomatic (Home Assistant)").account()

    assert silo.requests[-1].headers["User-Agent"] == "Silomatic (Home Assistant)"


async def test_profile_header_is_sent_only_where_a_profile_is_given(
    silo: FakeSilo, admin_client: SiloClient, profile_id: str
) -> None:
    """``X-Profile-Id`` follows the ``profile_id`` argument and is never sent empty."""
    await admin_client.user_libraries(profile_id)
    await admin_client.user_libraries(None)
    await admin_client.request("GET", "/user/libraries", profile_id="")
    await admin_client.profiles()

    with_profile, *without = silo.requests
    assert with_profile.profile_id == profile_id
    assert ["X-Profile-Id" in sent.headers for sent in without] == [False, False, False]


async def test_public_documents_are_read_without_the_key(
    silo: FakeSilo, admin_client: SiloClient, make_client: Callable[..., SiloClient]
) -> None:
    """The server documents need no credential, so none is sent, even when there is one."""
    info = await admin_client.system_info()
    identity = await make_client(None).server_identity()

    assert info == silo.system_info
    assert identity == {"server_id": "silo-fake-7d1c2b"}
    assert [(sent.path, "Authorization" in sent.headers) for sent in silo.requests] == [
        ("/system/info", False),
        ("/system/identity", False),
    ]


@pytest.mark.parametrize("missing", [None, ""])
async def test_a_client_without_a_key_refuses_before_asking_the_server(
    silo: FakeSilo, make_client: Callable[..., SiloClient], missing: str | None
) -> None:
    """A missing key is the same error as a refused one, raised without a request."""
    with pytest.raises(SiloAuthError) as raised:
        await make_client(missing).account()

    assert (raised.value.status, raised.value.code) == (401, "unauthorized")
    assert str(raised.value) == "HTTP 401: unauthorized: No API key configured"
    assert silo.requests == []


def test_query_writes_booleans_in_lowercase_repeats_lists_and_skips_none() -> None:
    """The API reads only ``true`` and ``false``, and refuses a parameter it was not asked."""
    query = api._query(
        {
            "skip_total": True,
            "refresh": False,
            "limit": 5,
            "q": None,
            "type": ["movie", "series"],
            "sort": "-added_at",
        }
    )

    assert query == [
        ("skip_total", "true"),
        ("refresh", "false"),
        ("limit", "5"),
        ("type", "movie"),
        ("type", "series"),
        ("sort", "-added_at"),
    ]
    assert api._query(None) is None
    assert api._query({}) is None
    assert api._query({"q": None, "type": []}) is None


@pytest.mark.parametrize("options", [{}, {"verify_ssl": True}, {"verify_ssl": False}])
async def test_tls_verification_is_switched_off_only_where_asked(
    silo: FakeSilo, http: aiohttp.ClientSession, monitor_key: str, options: dict[str, bool]
) -> None:
    """Requests, artwork and the events socket all follow ``verify_ssl``."""
    spy = SpySession(http)
    client = SiloClient(cast(aiohttp.ClientSession, spy), silo.url, monitor_key, **options)
    link = silo.add_artwork("posters/granite-tide.jpg")

    ticket = (await client.events_ticket())["ticket"]
    await client.fetch_image(link)
    async with client.connect_events(ticket, ["sessions"]):
        pass

    assert len(spy.options) == 3
    if options.get("verify_ssl", True):
        assert ["ssl" in sent for sent in spy.options] == [False, False, False]
    else:
        assert [sent["ssl"] for sent in spy.options] == [False, False, False]


async def test_requests_and_downloads_are_bounded_by_a_timeout(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str
) -> None:
    """Nothing waits for the server longer than a quarter of a minute by default."""
    spy = SpySession(http)
    client = SiloClient(cast(aiohttp.ClientSession, spy), silo.url, admin_key)

    await client.account()
    await client.request("GET", "/account/me", request_timeout=3)
    await client.fetch_image(silo.add_artwork("posters/granite-tide.jpg"))

    assert [sent["timeout"].total for sent in spy.options] == [15.0, 3, 15.0]


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_a_redirect_is_an_error_and_is_never_followed(
    silo: FakeSilo, admin_client: SiloClient, caplog: pytest.LogCaptureFixture, status: int
) -> None:
    """The key goes to the address the client was given and to no other."""
    caplog.set_level(logging.DEBUG, "custom_components.silomatic")
    async with FakeSilo() as elsewhere:
        silo.redirect_to = elsewhere.url
        silo.redirect_status = status

        with pytest.raises(SiloRedirectError) as raised:
            await admin_client.request("GET", "/admin/users", params={"limit": 1})

        assert elsewhere.requests == []
        target = f"{elsewhere.url}/api/v2/admin/users"
    assert raised.value.location == f"{target}?limit=1"
    # The message is shown to users and logged, so it does not name the target.
    assert str(raised.value) == "GET /admin/users was redirected to another address"
    # The query may hold the state of a login page, so not even this log has it.
    assert f"GET /admin/users was redirected to {target}\n" in caplog.text
    assert {record.levelno for record in caplog.records} == {logging.DEBUG}
    assert isinstance(raised.value, SiloConnectionError)
    assert len(silo.requests) == 1


@pytest.mark.parametrize(
    ("location", "expected"),
    [("/login?next=1", "{url}/login?next=1"), (None, None), ("http://[bad", "http://[bad")],
)
async def test_the_target_of_a_redirect_is_kept_as_an_absolute_address(
    silo: FakeSilo, admin_client: SiloClient, location: str | None, expected: str | None
) -> None:
    """A relative target is resolved; a missing or malformed one is still an error."""
    headers = {} if location is None else {"Location": location}
    silo.respond("/account/me", status=302, headers=headers)

    with pytest.raises(SiloRedirectError) as raised:
        await admin_client.account()

    assert raised.value.location == (expected and expected.format(url=silo.url))


#: Targets that no request can go to.
NO_HOST = ["mailto:admin@silo.test", "javascript:void(0)"]


@pytest.mark.parametrize("target", NO_HOST)
async def test_a_redirect_to_something_without_a_host(
    silo: FakeSilo, admin_client: SiloClient, target: str
) -> None:
    """Still a redirect, not an answer without JSON, and the text does not name it."""
    silo.respond("/account/me", status=302, headers={"Location": target})

    with pytest.raises(SiloRedirectError) as raised:
        await admin_client.account()

    assert str(raised.value) == "GET /account/me was redirected to a malformed address"
    assert raised.value.location == target


@pytest.mark.parametrize("target", ["https://silo.test", *NO_HOST])
async def test_a_redirected_command_is_not_repeated(
    silo: FakeSilo, monitor_client: SiloClient, target: str
) -> None:
    """It was not applied, and the same address would answer the same."""
    silo.respond("/admin/sessions/*", status=302, headers={"Location": target})

    with pytest.raises(SiloRedirectError):
        await monitor_client.session_command("s-1", "pause")

    assert len(silo.requests) == 1


# ------------------------------------------------------------------ rate limits


@pytest.mark.parametrize(("retry_after", "wait"), [(None, 1), (0, 0), (1, 1), (5, 5)])
@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_a_short_rate_limit_is_waited_out(
    silo: FakeSilo,
    monitor_client: SiloClient,
    naps: list[float],
    method: str,
    retry_after: int | None,
    wait: int,
) -> None:
    """The limiter refuses before the operation runs, so every method may be repeated."""
    path = "/events/ws-ticket" if method == "POST" else "/admin/server/status"
    silo.rate_limit(path, retry_after, times=3)

    assert await monitor_client.request(method, path)

    assert naps == [wait] * 3
    assert [sent.status for sent in silo.requests] == [429, 429, 429, 200]


async def test_a_fourth_rate_limit_in_a_row_is_raised(
    silo: FakeSilo, admin_client: SiloClient, naps: list[float]
) -> None:
    """Three waits are enough to tell a burst from a server that stays closed."""
    silo.rate_limit("/account/me", 2)

    with pytest.raises(SiloRateLimitError) as raised:
        await admin_client.account()

    assert raised.value.retry_after == 2
    assert naps == [2, 2, 2]
    assert len(silo.requests) == 4


async def test_a_long_rate_limit_is_raised_at_once(
    silo: FakeSilo, admin_client: SiloClient, naps: list[float]
) -> None:
    """Nobody should stand still that long; the caller decides what to do."""
    silo.rate_limit("/account/me", 6)

    with pytest.raises(SiloRateLimitError) as raised:
        await admin_client.account()

    assert raised.value.retry_after == 6
    assert naps == []
    assert len(silo.requests) == 1


async def test_a_burst_over_the_budget_of_a_key_succeeds(
    silo: FakeSilo, admin_client: SiloClient, monitor_client: SiloClient, naps: list[float]
) -> None:
    """Forty requests in a row against a budget of twenty, as a setup makes them."""
    silo.key_budget = 20
    silo.clock = lambda: sum(naps)

    for _ in range(40):
        await admin_client.account()

    assert naps == [1]
    assert [sent.status for sent in silo.requests].count(429) == 1
    # Another key has its own budget.
    await monitor_client.server_status()
    assert naps == [1]


# ---------------------------------------------------------------------- answers


async def test_an_answer_without_a_body_is_none(
    silo: FakeSilo, admin_client: SiloClient, profile_id: str
) -> None:
    """A 204 and an empty 200 both read as None, and as an empty document."""
    item = silo.add_item("Granite Tide")
    silo.respond("/account/me", "", content_type="application/json")

    assert await admin_client.set_watched(profile_id, item["content_id"], True) is None
    assert silo.requests[-1].status == 204
    assert await admin_client.request("GET", "/account/me") is None
    assert await admin_client.account() == {}


async def test_a_document_that_is_not_an_object_reads_as_empty(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """The typed readers never hand a list or a number to code that expects a mapping."""
    silo.respond("/account/me", [1, 2, 3])
    silo.respond("/home/sections", {"sections": [{"id": "s1"}, "stray", None]})

    assert await admin_client.request("GET", "/account/me") == [1, 2, 3]
    assert await admin_client.account() == {}
    assert await admin_client.home_sections("any") == [{"id": "s1"}]


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        ("<html><body>Sign in</body></html>", "text/html"),
        ('{"id": ', "application/json"),
        (b"\xff\xfe\x00", "application/json"),
    ],
)
async def test_an_answer_that_is_not_json_is_a_response_error(
    silo: FakeSilo, admin_client: SiloClient, body: str | bytes, content_type: str
) -> None:
    """A login page or a broken body is told apart from a server that is down."""
    silo.respond("/account/me", body, content_type=content_type)

    with pytest.raises(SiloResponseError) as raised:
        await admin_client.account()

    assert str(raised.value) == "GET /account/me did not answer with JSON"
    assert isinstance(raised.value, SiloConnectionError)
    assert isinstance(raised.value.__cause__, ValueError)


# ----------------------------------------------------------------------- errors


@pytest.mark.parametrize(
    ("status", "error_class", "code"),
    [
        (400, SiloApiError, "malformed_request"),
        (401, SiloAuthError, "unauthorized"),
        (403, SiloPermissionError, "permission_denied"),
        (404, SiloNotFoundError, "not_found"),
        (408, SiloUnavailableError, "error"),
        (409, SiloConflictError, "conflict"),
        (412, SiloApiError, "precondition_failed"),
        (422, SiloApiError, "validation_failed"),
        (428, SiloApiError, "precondition_required"),
        (429, SiloRateLimitError, "rate_limited"),
        (500, SiloUnavailableError, "internal_error"),
        (501, SiloApiError, "capability_unsupported"),
        (503, SiloUnavailableError, "dependency_unavailable"),
    ],
)
async def test_each_status_raises_its_error_class(
    silo: FakeSilo,
    admin_client: SiloClient,
    status: int,
    error_class: type[SiloApiError],
    code: str,
) -> None:
    """The class says what kind of failure it is; the code is the problem's identifier."""
    silo.fail("/account/me", status, detail="The fake said no.")

    with pytest.raises(SiloApiError) as raised:
        await admin_client.account()

    error = raised.value
    assert type(error) is error_class
    assert (error.status, error.code, error.detail) == (status, code, "The fake said no.")
    assert str(error) == f"HTTP {status}: {code}: The fake said no."
    assert (error.retry_after, error.latest_sequence) == (None, None)


async def test_the_members_of_a_problem_document_are_kept_on_the_error(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """Type, title and detail of an ``application/problem+json`` body are all read."""
    silo.respond(
        "/account/me",
        {
            "type": f"{PROBLEM_BASE}capability_disabled",
            "title": "Capability disabled",
            "status": 409,
            "detail": "Requests are switched off on this server.",
            "instance": "urn:silo:request:000000000000000000000001",
        },
        status=409,
        content_type="application/problem+json",
    )

    with pytest.raises(SiloConflictError) as raised:
        await admin_client.account()

    error = raised.value
    assert (error.code, error.title, error.detail) == (
        "capability_disabled",
        "Capability disabled",
        "Requests are switched off on this server.",
    )
    assert str(error) == "HTTP 409: capability_disabled: Requests are switched off on this server."


@pytest.mark.parametrize(
    ("body", "parts", "text"),
    [
        (
            {"type": f"{PROBLEM_BASE}not_found", "title": "Not found"},
            ("not_found", "Not found", None),
            "HTTP 404: not_found: Not found",
        ),
        (
            {"type": f"{PROBLEM_BASE}not_found/", "detail": "No such item."},
            ("not_found", None, "No such item."),
            "HTTP 404: not_found: No such item.",
        ),
        # A code member, where a server sends one, is more specific than the type.
        (
            {"type": f"{PROBLEM_BASE}conflict", "code": "idempotency_conflict"},
            ("idempotency_conflict", None, None),
            "HTTP 404: idempotency_conflict",
        ),
        ({"type": 7, "title": 5, "detail": ["x"], "code": None}, (None, None, None), "HTTP 404"),
        ({}, (None, None, None), "HTTP 404"),
        (["not", "an", "object"], (None, None, None), "HTTP 404"),
        ("<html><body>404 Not Found</body></html>", (None, None, None), "HTTP 404"),
        ("", (None, None, None), "HTTP 404"),
    ],
)
async def test_an_error_is_built_from_whatever_the_body_holds(
    silo: FakeSilo,
    admin_client: SiloClient,
    body: Any,
    parts: tuple[str | None, str | None, str | None],
    text: str,
) -> None:
    """The status alone decides the class; a body that says less only shortens the message."""
    silo.respond("/account/me", body, status=404)

    with pytest.raises(SiloNotFoundError) as raised:
        await admin_client.account()

    error = raised.value
    assert (error.code, error.title, error.detail) == parts
    assert str(error) == text


async def test_the_server_refuses_an_unknown_key(
    silo: FakeSilo, make_client: Callable[..., SiloClient]
) -> None:
    """A key the server does not know is an authentication error."""
    with pytest.raises(SiloAuthError) as raised:
        await make_client("sa_fake_never_issued").account()

    assert (raised.value.status, raised.value.code) == (401, "unauthorized")
    assert silo.requests[-1].status == 401


async def test_the_server_refuses_a_scoped_key_outside_its_scopes(
    monitor_client: SiloClient,
) -> None:
    """A monitoring key may not read the dashboard totals."""
    with pytest.raises(SiloPermissionError) as raised:
        await monitor_client.admin_stats()

    assert (raised.value.status, raised.value.code) == (403, "permission_denied")


async def test_the_server_refuses_an_undeclared_query_parameter(admin_client: SiloClient) -> None:
    """A validation error has no class of its own; its status and code tell it apart."""
    with pytest.raises(SiloApiError) as raised:
        await admin_client.request("GET", "/admin/sessions", params={"include_everything": True})

    assert type(raised.value) is SiloApiError
    assert (raised.value.status, raised.value.code) == (422, "validation_failed")


async def test_an_operation_the_server_does_not_have_is_not_found(admin_client: SiloClient) -> None:
    """An older server build answers 404 for a path it does not know."""
    with pytest.raises(SiloNotFoundError) as raised:
        await admin_client.request("GET", "/admin/sessions/forecast")

    assert raised.value.code == "not_found"


@pytest.mark.parametrize(
    ("header", "expected"),
    [("17", 17), ("0", 0), ("Wed, 21 Oct 2026 07:28:00 GMT", None), ("soon", None), ("1.5", None)],
)
async def test_retry_after_is_read_as_whole_seconds(
    silo: FakeSilo, admin_client: SiloClient, header: str, expected: int | None
) -> None:
    """Only the delay form is understood; a date or junk reads as no hint."""
    silo.fail("/account/me", 429, headers={"Retry-After": header})

    with pytest.raises(SiloRateLimitError) as raised:
        await admin_client.account()

    assert raised.value.retry_after == expected


async def test_retry_after_is_read_on_any_error_status(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """A dependency that is down says when to come back, too."""
    silo.fail("/account/me", 503, headers={"Retry-After": "20"})

    with pytest.raises(SiloUnavailableError) as raised:
        await admin_client.account()

    assert raised.value.retry_after == 20


@pytest.mark.parametrize(
    ("header", "expected"), [("1700000000123", 1700000000123), ("latest", None), ("", None)]
)
async def test_latest_sequence_is_read_from_its_header(
    silo: FakeSilo, admin_client: SiloClient, header: str, expected: int | None
) -> None:
    """A stale command is told the sequence to go above."""
    silo.fail("/account/me", 409, headers={"X-Silo-Latest-Sequence": header})

    with pytest.raises(SiloConflictError) as raised:
        await admin_client.account()

    assert raised.value.latest_sequence == expected


async def test_a_request_that_times_out_is_a_connection_error_that_says_so(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """It has a class of its own, for callers that can do without this one answer."""
    silo.stall("/account/me")

    with pytest.raises(SiloConnectionError) as raised:
        await admin_client.request("GET", "/account/me", request_timeout=0.05)

    assert type(raised.value) is SiloTimeoutError
    assert str(raised.value) == "GET /account/me timed out"


async def test_a_connection_the_server_drops_is_a_connection_error(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """A server that goes away in the middle of a request did not answer."""
    silo.drop("/account/me")

    with pytest.raises(SiloConnectionError) as raised:
        await admin_client.account()

    assert type(raised.value) is SiloConnectionError
    reason = str(raised.value).removeprefix("GET /account/me failed: ")
    assert issubclass(getattr(aiohttp, reason), aiohttp.ClientError)


async def test_a_refused_connection_is_a_connection_error(
    silo: FakeSilo,
    admin_client: SiloClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Nothing listening is reported without the address, which only the debug log has."""
    caplog.set_level(logging.DEBUG, "custom_components.silomatic")
    await silo.close()
    if sys.platform == "win32":
        # Windows tries a refused local connection again for two seconds
        # before it reports it. Report it at once in its place.
        async def refuse(sock: Any, address: Any) -> None:
            raise ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")

        monkeypatch.setattr(asyncio.get_running_loop(), "sock_connect", refuse)

    with pytest.raises(SiloConnectionError) as raised:
        await admin_client.account()

    assert type(raised.value) is SiloConnectionError
    assert str(raised.value) == "GET /account/me failed: ClientConnectorError"
    # Home Assistant logs some errors with their traceback.
    shown = "".join(traceback.format_exception(raised.value))
    assert "Cannot connect" not in shown
    assert "127.0.0.1" not in shown
    (record,) = [record for record in caplog.records if "Cannot connect" in record.getMessage()]
    assert record.levelno == logging.DEBUG


# -------------------------------------------------------------- items and paged


async def test_items_returns_the_rows_and_drops_what_is_not_one(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """A stray value among the rows does not reach the caller."""
    silo.respond("/libraries", {"items": [{"id": "1"}, "stray", None, 7, {"id": "2"}]})

    assert await admin_client.items("/libraries") == [{"id": "1"}, {"id": "2"}]


@pytest.mark.parametrize("document", [{}, {"items": None}, {"items": "rows"}, [], "rows", 5])
async def test_items_of_a_document_without_rows_is_empty(
    silo: FakeSilo, admin_client: SiloClient, document: Any
) -> None:
    """A missing or malformed ``items`` member means no rows."""
    silo.respond("/libraries", json.dumps(document), content_type="application/json")

    assert await admin_client.libraries() == []


async def test_paged_follows_the_cursor_to_the_last_page(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    """Every page is asked for with the largest limit and the cursor of the page before."""
    silo.max_page_size = 2
    expected = [silo.add_session()["session_id"] for _ in range(5)]

    rows = await monitor_client.sessions()

    assert [row["session_id"] for row in rows] == expected
    pages = silo.requests_to("/admin/sessions")
    assert [page.query["limit"] for page in pages] == ["200", "200", "200"]
    cursors = [page.query.get("cursor") for page in pages]
    assert cursors[0] is None
    assert cursors[1]
    assert cursors[2]
    assert cursors[1] != cursors[2]
    assert all(set(page.query) <= {"limit", "cursor"} for page in pages)


async def test_paged_sends_the_callers_parameters_with_every_page(
    silo: FakeSilo, monitor_client: SiloClient, viewer: dict[str, Any]
) -> None:
    """A filter applies to the whole listing, not to its first page."""
    silo.max_page_size = 2
    silo.add_session()
    expected = [silo.add_session(user=viewer)["session_id"] for _ in range(3)]

    rows = await monitor_client.paged("/admin/sessions", params={"user_id": viewer["id"]})

    assert [row["session_id"] for row in rows] == expected
    pages = silo.requests_to("/admin/sessions")
    assert [page.query["user_id"] for page in pages] == [viewer["id"], viewer["id"]]


@pytest.mark.parametrize(
    "page",
    [
        {"has_more": False},
        # Either sign of the end is enough.
        {"has_more": False, "next_cursor": "c2"},
        {"has_more": True},
        {"has_more": True, "next_cursor": ""},
        None,
        "not a page",
    ],
)
async def test_paged_stops_when_the_page_does_not_lead_on(
    silo: FakeSilo, admin_client: SiloClient, page: Any
) -> None:
    """Without both a cursor and the promise of more there is no next request."""
    silo.respond("/admin/users", {"items": [{"id": "1"}], "page": page})

    assert await admin_client.admin_users() == [{"id": "1"}]
    assert len(silo.requests_to("/admin/users")) == 1


async def test_paged_gives_up_on_a_listing_that_never_ends(
    silo: FakeSilo, admin_client: SiloClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A server that keeps promising more is asked a bounded number of times."""
    monkeypatch.setattr(api, "MAX_PAGES", 4)
    silo.respond(
        "/admin/users", {"items": [{"id": "1"}], "page": {"has_more": True, "next_cursor": "c"}}
    )

    rows = await admin_client.admin_users()

    assert rows == [{"id": "1"}] * 4
    assert [sent.query.get("cursor") for sent in silo.requests] == [None, "c", "c", "c"]


async def test_paged_stops_at_max_items_and_keeps_whole_pages(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    """``max_items`` ends the paging; it does not cut the page that crossed it."""
    silo.max_page_size = 2
    for _ in range(5):
        silo.add_session()

    rows = await monitor_client.paged("/admin/sessions", max_items=3)

    assert len(rows) == 4
    assert len(silo.requests_to("/admin/sessions")) == 2


# ------------------------------------------------------------- session commands


async def test_a_command_carries_a_new_identity_and_the_clock_as_its_sequence(
    silo: FakeSilo, monitor_client: SiloClient, playing: str, clock: list[float]
) -> None:
    """The body is the command id and a sequence, and the receipt comes back as it is."""
    receipt = await monitor_client.session_command(playing, "pause")

    (sent,) = silo.requests
    assert (sent.method, sent.path) == ("POST", f"/admin/sessions/{playing}/pause")
    assert set(sent.body) == {"command_id", "sequence"}
    assert sent.body["sequence"] == FROZEN_MS
    assert uuid.UUID(sent.body["command_id"]).version == 4
    assert receipt == {
        "command_id": sent.body["command_id"],
        "sequence": FROZEN_MS,
        "outcome": "applied",
        "delivery": "dispatched",
    }
    assert silo.sessions[playing]["is_paused"] is True


async def test_sequences_rise_within_a_session_while_the_clock_stands_still(
    silo: FakeSilo, monitor_client: SiloClient, playing: str, clock: list[float]
) -> None:
    """Two commands in one millisecond are still ordered; each session counts for itself."""
    other = silo.add_session()["session_id"]

    await monitor_client.session_command(playing, "pause")
    await monitor_client.session_command(playing, "resume")
    await monitor_client.session_command(other, "pause")
    clock[0] += 60
    await monitor_client.session_command(playing, "pause")

    assert [(sent["session_id"], sent["action"], sent["sequence"]) for sent in silo.commands] == [
        (playing, "pause", FROZEN_MS),
        (playing, "resume", FROZEN_MS + 1),
        (other, "pause", FROZEN_MS),
        (playing, "pause", FROZEN_MS + 60_000),
    ]
    assert len({sent["command_id"] for sent in silo.commands}) == 4
    assert [sent.status for sent in silo.requests] == [202, 202, 202, 202]


async def test_a_message_command_sends_its_text_and_title_but_no_deadline(
    silo: FakeSilo, monitor_client: SiloClient, playing: str
) -> None:
    """A message is shown, not timed: the deadline belongs to the other commands."""
    await monitor_client.session_command(
        playing,
        "message",
        message="Dinner is ready",
        title="Kitchen",
        reason="family",
        deadline_ms=500,
    )

    sent = silo.requests[-1]
    assert sent.path == f"/admin/sessions/{playing}/message"
    assert without_identity(sent.body) == {
        "message": "Dinner is ready",
        "title": "Kitchen",
        "reason": "family",
    }
    assert sent.status == 202


async def test_a_command_leaves_out_what_was_not_given(
    silo: FakeSilo, monitor_client: SiloClient, playing: str
) -> None:
    """An empty title or reason is not sent as an empty string."""
    await monitor_client.session_command(playing, "message", message="Hello", title="", reason="")
    await monitor_client.session_command(playing, "stop", reason="Bedtime", message="ignored")

    message, stop = silo.requests
    assert without_identity(message.body) == {"message": "Hello"}
    assert without_identity(stop.body) == {"reason": "Bedtime"}
    assert playing not in silo.sessions


@pytest.mark.parametrize(
    ("asked", "sent"),
    [(2500, 2500), (1, 1), (0, 1), (-5, 1), (10000, 10000), (99999, 10000), (750.9, 750)],
)
async def test_the_deadline_is_kept_within_what_the_client_allows(
    silo: FakeSilo, monitor_client: SiloClient, playing: str, asked: float, sent: int
) -> None:
    """A deadline is a whole number of milliseconds from 1 to 10000."""
    await monitor_client.session_command(playing, "pause", deadline_ms=asked)

    assert without_identity(silo.requests[-1].body) == {"deadline_ms": sent}
    assert silo.requests[-1].status == 202


@pytest.mark.parametrize(
    ("action", "options", "text"),
    [
        ("terminate", {}, "unknown session command: terminate"),
        ("rewind", {}, "unknown session command: rewind"),
        ("message", {}, "a message command needs text"),
        ("message", {"message": "", "title": "Kitchen"}, "a message command needs text"),
    ],
)
async def test_a_command_that_cannot_be_sent_is_refused_before_any_request(
    silo: FakeSilo,
    monitor_client: SiloClient,
    playing: str,
    action: str,
    options: dict[str, str],
    text: str,
) -> None:
    """An unknown action or a message without text is a programming error."""
    with pytest.raises(ValueError, match=text):
        await monitor_client.session_command(playing, action, **options)

    assert silo.requests == []


async def test_a_session_id_is_escaped_into_one_path_segment(
    silo: FakeSilo, admin_client: SiloClient, monitor_client: SiloClient
) -> None:
    """An id with a slash or a space cannot reach another operation."""
    session_id = silo.add_session(session_id="living room/tv 1")["session_id"]

    await admin_client.session_command(session_id, "pause")

    assert silo.requests[-1].raw_path == "/api/v2/admin/sessions/living%20room%2Ftv%201/pause"
    assert silo.sessions[session_id]["is_paused"] is True

    # The server refuses a scoped key any path with an escaped slash, so a
    # monitoring key cannot command such a session at all.
    with pytest.raises(SiloPermissionError):
        await monitor_client.session_command(session_id, "resume")
    assert silo.sessions[session_id]["is_paused"] is True


async def test_a_stale_sequence_is_sent_again_above_the_servers_latest(
    silo: FakeSilo,
    make_client: Callable[..., SiloClient],
    monitor_key: str,
    playing: str,
    clock: list[float],
) -> None:
    """A controller whose clock is behind another's recovers with one more request."""
    ahead, behind = make_client(monitor_key), make_client(monitor_key)
    clock[0] = FROZEN + 100
    await ahead.session_command(playing, "pause")
    clock[0] = FROZEN
    silo.clear_requests()

    receipt = await behind.session_command(playing, "resume")

    refused, applied = silo.requests
    assert (refused.status, applied.status) == (409, 202)
    assert refused.body["sequence"] == FROZEN_MS
    assert applied.body["sequence"] == FROZEN_MS + 100_001
    assert refused.body["command_id"] != applied.body["command_id"]
    assert (receipt["sequence"], receipt["outcome"]) == (FROZEN_MS + 100_001, "applied")
    assert silo.sessions[playing]["is_paused"] is False

    # The client remembers the server's latest: the next command needs one request.
    silo.clear_requests()
    await behind.session_command(playing, "pause")

    (following,) = silo.requests
    assert (following.status, following.body["sequence"]) == (202, FROZEN_MS + 100_002)


async def test_a_conflict_that_names_no_sequence_is_raised_at_once(
    silo: FakeSilo, monitor_client: SiloClient, clock: list[float]
) -> None:
    """A session that cannot be reached is not a stale sequence; trying again would not help."""
    session_id = silo.add_session(has_playback_control=False)["session_id"]

    with pytest.raises(SiloConflictError) as raised:
        await monitor_client.session_command(session_id, "pause")

    assert raised.value.latest_sequence is None
    assert len(silo.requests) == 1


async def test_a_second_stale_answer_is_raised_instead_of_tried_forever(
    silo: FakeSilo, monitor_client: SiloClient, playing: str, clock: list[float]
) -> None:
    """The sequence is raised once per command."""
    silo.fail(
        f"/admin/sessions/{playing}/pause",
        409,
        headers={"X-Silo-Latest-Sequence": str(FROZEN_MS + 5)},
    )

    with pytest.raises(SiloConflictError) as raised:
        await monitor_client.session_command(playing, "pause")

    assert raised.value.latest_sequence == FROZEN_MS + 5
    assert [sent.body["sequence"] for sent in silo.requests] == [FROZEN_MS, FROZEN_MS + 6]


async def test_a_command_whose_answer_was_lost_is_replayed_with_the_same_identity(
    silo: FakeSilo, monitor_client: SiloClient, playing: str, clock: list[float]
) -> None:
    """The server applied it once and answers the replay from its ledger."""
    silo.drop(f"/admin/sessions/{playing}/pause", times=1, after=True)

    receipt = await monitor_client.session_command(playing, "pause")

    lost, replay = silo.requests
    assert lost.body == replay.body
    assert (lost.status, replay.status) == (None, 200)
    assert receipt["outcome"] == "replayed"
    assert [(sent["action"], sent["sequence"]) for sent in silo.commands] == [("pause", FROZEN_MS)]


async def test_a_command_that_met_a_server_error_is_replayed_once(
    silo: FakeSilo, monitor_client: SiloClient, playing: str, clock: list[float]
) -> None:
    """A 5xx leaves the outcome unknown, so the same identity is sent again."""
    silo.fail(f"/admin/sessions/{playing}/pause", 503, times=1)

    receipt = await monitor_client.session_command(playing, "pause")

    failed, replay = silo.requests
    assert failed.body == replay.body
    assert (failed.status, replay.status) == (503, 202)
    assert receipt["outcome"] == "applied"


async def test_a_command_that_keeps_failing_is_raised_after_one_replay(
    silo: FakeSilo, monitor_client: SiloClient, playing: str, clock: list[float]
) -> None:
    """Two attempts, both with the same identity, and then the error."""
    silo.fail(f"/admin/sessions/{playing}/pause", 503)

    with pytest.raises(SiloUnavailableError):
        await monitor_client.session_command(playing, "pause")

    first, second = silo.requests
    assert first.body == second.body
    assert silo.commands == []


async def test_a_command_the_server_refuses_is_not_sent_again(
    silo: FakeSilo, monitor_client: SiloClient, user_client: SiloClient, playing: str
) -> None:
    """Not found and not allowed are answers, not unknown outcomes."""
    with pytest.raises(SiloNotFoundError):
        await monitor_client.session_command("ended-long-ago", "pause")
    with pytest.raises(SiloPermissionError):
        await user_client.session_command(playing, "pause")

    assert [sent.status for sent in silo.requests] == [404, 403]
    assert silo.sessions[playing]["is_paused"] is False


async def test_forget_session_starts_the_sequence_from_the_clock_again(
    silo: FakeSilo, monitor_client: SiloClient, playing: str, clock: list[float]
) -> None:
    """Forgetting drops the bookkeeping; the server's stale answer then puts it right."""
    await monitor_client.session_command(playing, "pause")
    await monitor_client.session_command(playing, "resume")
    monitor_client.forget_session(playing)
    monitor_client.forget_session("never-commanded")
    silo.clear_requests()

    await monitor_client.session_command(playing, "pause")

    first, second = silo.requests
    assert (first.status, first.body["sequence"]) == (409, FROZEN_MS)
    assert (second.status, second.body["sequence"]) == (202, FROZEN_MS + 2)


async def test_a_command_that_a_later_one_overtook_is_not_issued_again(
    silo: FakeSilo, monitor_client: SiloClient, playing: str, clock: list[float]
) -> None:
    """A pause that was held up must not undo the resume that came after it."""
    path = f"/admin/sessions/{playing}/pause"
    silo.stall(path, times=1)
    pause = asyncio.create_task(monitor_client.session_command(playing, "pause"))
    await silo.wait_until(lambda: bool(silo.requests_to(path)))
    await monitor_client.session_command(playing, "resume")
    silo.release()

    with pytest.raises(SiloConflictError):
        await pause

    assert len(silo.requests_to(path)) == 1
    assert [sent["action"] for sent in silo.commands] == ["resume"]
    assert silo.sessions[playing]["is_paused"] is False


async def test_a_stale_answer_to_a_replay_is_raised(
    silo: FakeSilo, monitor_client: SiloClient, playing: str, clock: list[float]
) -> None:
    """Another controller's newer command won while this one's outcome was unknown."""
    path = f"/admin/sessions/{playing}/pause"
    silo.fail(path, 503, times=1)
    silo.fail(path, 409, headers={"X-Silo-Latest-Sequence": str(FROZEN_MS + 5)})

    with pytest.raises(SiloConflictError):
        await monitor_client.session_command(playing, "pause")

    first, replay = silo.requests
    assert first.body == replay.body


# -------------------------------------------------------------------- terminate


async def test_terminate_session_is_repeated_once_after_a_server_error(
    silo: FakeSilo, monitor_client: SiloClient, playing: str
) -> None:
    """The error may follow a revocation that completed; repeating it converges."""
    silo.fail(f"/admin/sessions/{playing}/terminate", 503, times=1, after=True)

    receipt = await monitor_client.terminate_session(playing, reason="Bedtime")

    first, second = silo.requests
    assert first.body == second.body == {"reason": "Bedtime"}
    assert (receipt["authority_revoked"], receipt["already_revoked"]) == (True, True)

    silo.fail(f"/admin/sessions/{playing}/terminate", 503)
    with pytest.raises(SiloUnavailableError):
        await monitor_client.terminate_session(playing)
    assert len(silo.requests) == 4


async def test_terminate_session_posts_the_reason_and_returns_the_receipt(
    silo: FakeSilo, monitor_client: SiloClient, playing: str
) -> None:
    """Terminate has no sequence: it is a plain request with an optional reason."""
    receipt = await monitor_client.terminate_session(playing, reason="Bedtime")

    (sent,) = silo.requests
    assert (sent.method, sent.path) == ("POST", f"/admin/sessions/{playing}/terminate")
    assert sent.body == {"reason": "Bedtime"}
    assert (receipt["session_id"], receipt["durable_state"]) == (playing, "stopped")
    assert (receipt["authority_revoked"], receipt["already_revoked"]) == (True, False)
    assert playing not in silo.sessions


async def test_terminate_session_without_a_reason_sends_an_empty_object(
    silo: FakeSilo, monitor_client: SiloClient, playing: str
) -> None:
    """The operation requires a JSON body even when there is nothing to say."""
    await monitor_client.terminate_session(playing)

    (sent,) = silo.requests
    assert sent.text == "{}"
    assert sent.headers["Content-Type"] == "application/json"
    assert sent.status == 200


async def test_terminate_session_of_an_unknown_session_is_not_found(
    monitor_client: SiloClient,
) -> None:
    """A session that never was cannot be terminated."""
    with pytest.raises(SiloNotFoundError):
        await monitor_client.terminate_session("ended-long-ago")


async def test_terminate_session_needs_the_control_scope(
    silo: FakeSilo, make_client: Callable[..., SiloClient], playing: str
) -> None:
    """A key that may only watch is refused, and the session plays on."""
    watcher = make_client(silo.add_key(scopes=(MONITOR,)))

    with pytest.raises(SiloPermissionError):
        await watcher.terminate_session(playing)

    assert playing in silo.sessions


# ------------------------------------------------------- history and catalog ids


async def test_playback_history_entry_reads_how_a_session_ended(
    silo: FakeSilo, monitor_client: SiloClient, playing: str
) -> None:
    """There is no entry until the server has written one."""
    with pytest.raises(SiloNotFoundError):
        await monitor_client.playback_history_entry(playing)

    silo.add_history(silo.sessions[playing], end_reason=None)
    assert (await monitor_client.playback_history_entry(playing))["end_reason"] is None
    silo.add_history(playing, end_reason="terminated")
    entry = await monitor_client.playback_history_entry(playing)

    assert (entry["session_id"], entry["end_reason"]) == (playing, "terminated")
    assert silo.requests[-1].raw_path == f"/api/v2/admin/playback-history/{playing}"


async def test_playback_history_entry_escapes_the_id(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    """An id stays one path segment."""
    with pytest.raises(SiloApiError):
        await monitor_client.playback_history_entry("a/b")

    assert silo.requests[-1].raw_path == "/api/v2/admin/playback-history/a%2Fb"


async def test_admin_catalog_items_returns_the_items_a_library_still_holds(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    """One ``content_ids`` parameter per id; what the server does not hold is absent."""
    films, more = silo.add_library("Films"), silo.add_library("More films")
    hidden = silo.add_library("Hidden", enabled=False)
    kept = silo.add_item("Granite Tide", library=films, year=2024)
    silo.put_in_library(kept, more)
    silo.take_from_library(kept, films)
    gone = silo.add_item("Low Water", library=films)
    silo.take_from_library(gone, films)
    unseen = silo.add_item("Undertow", library=hidden)
    silo.add_item("Not asked for", library=films)
    ids = [kept["content_id"], gone["content_id"], unseen["content_id"], "no-such-id"]

    rows = await monitor_client.admin_catalog_items([*ids, kept["content_id"]])

    assert [row["content_id"] for row in rows] == [kept["content_id"]]
    assert rows[0]["library_ids"] == [more["id"]]
    assert (rows[0]["added_at"], rows[0]["year"]) == (kept["added_at"], 2024)
    (sent,) = silo.requests
    assert [value for name, value in sent.query_items if name == "content_ids"] == ids


async def test_admin_catalog_items_follows_the_pages(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    """A server that serves smaller pages still gives every row."""
    films = silo.add_library("Films")
    ids = [silo.add_item(f"Film {number}", library=films)["content_id"] for number in range(5)]
    silo.max_page_size = 2

    rows = await monitor_client.admin_catalog_items(ids)

    assert [row["content_id"] for row in rows] == ids


async def test_admin_catalog_items_bounds_what_it_asks_for(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    """No ids must not list the whole catalog, and too many are refused."""
    assert await monitor_client.admin_catalog_items([]) == []
    with pytest.raises(ValueError, match="at most 50"):
        await monitor_client.admin_catalog_items([str(number) for number in range(51)])
    assert silo.requests == []

    assert await monitor_client.admin_catalog_items([str(number) for number in range(50)]) == []
    assert len(silo.requests) == 1


async def test_admin_catalog_items_needs_the_monitoring_scope(user_client: SiloClient) -> None:
    """A key that only browses is refused."""
    with pytest.raises(SiloPermissionError):
        await user_client.admin_catalog_items(["c-1"])


# --------------------------------------------------------------------- API keys


async def test_create_admin_api_key_sends_label_and_scopes_and_returns_the_secret(
    silo: FakeSilo, admin_client: SiloClient, make_client: Callable[..., SiloClient]
) -> None:
    """The scopes may come from any iterable; the new key works at once."""
    created = await admin_client.create_admin_api_key("Silomatic", iter(MONITOR_SCOPES))

    (sent,) = silo.requests
    assert (sent.method, sent.path, sent.status) == ("POST", "/admin/api-keys", 201)
    assert sent.body == {
        "label": "Silomatic",
        "scopes": ["admin:monitor:read", "admin:sessions:control"],
    }
    assert created["label"] == "Silomatic"
    assert created["scopes"] == ["admin:monitor:read", "admin:sessions:control"]
    assert silo.keys[created["key"]].key_id == created["id"]
    assert await make_client(created["key"]).sessions() == []


async def test_only_an_unscoped_administrator_key_creates_keys(
    silo: FakeSilo, monitor_client: SiloClient, user_client: SiloClient
) -> None:
    """A scoped key and a user's key are both refused."""
    for client in (monitor_client, user_client):
        with pytest.raises(SiloPermissionError):
            await client.create_admin_api_key("Silomatic", MONITOR_SCOPES)

    assert len(silo.keys) == 2


async def test_delete_admin_api_key_sends_the_precondition_the_operation_requires(
    silo: FakeSilo, admin_client: SiloClient, make_client: Callable[..., SiloClient]
) -> None:
    """The deletion is guarded: without ``If-Match`` the server answers 428."""
    created = await admin_client.create_admin_api_key("Silomatic", MONITOR_SCOPES)

    assert await admin_client.delete_admin_api_key(created["id"]) is None

    sent = silo.requests[-1]
    assert (sent.method, sent.path, sent.status) == (
        "DELETE",
        f"/admin/api-keys/{created['id']}",
        204,
    )
    assert sent.headers["If-Match"] == "*"
    assert created["key"] not in silo.keys
    with pytest.raises(SiloAuthError):
        await make_client(created["key"]).sessions()


async def test_delete_admin_api_key_of_an_unknown_key_is_not_found(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """A key that is gone already is reported, and its id stays in one path segment."""
    with pytest.raises(SiloNotFoundError):
        await admin_client.delete_admin_api_key("no/such key")

    assert silo.requests[-1].raw_path == "/api/v2/admin/api-keys/no%2Fsuch%20key"


# ----------------------------------------------------------------------- events


async def test_events_ticket_is_minted_without_a_profile_or_a_body(
    silo: FakeSilo, monitor_client: SiloClient, monitor_key: str
) -> None:
    """A monitoring key mints as itself, and the document comes back as it is."""
    ticket = await monitor_client.events_ticket()

    (sent,) = silo.requests
    assert (sent.method, sent.path, sent.text) == ("POST", "/events/ws-ticket", "")
    assert sent.bearer == monitor_key
    assert "X-Profile-Id" not in sent.headers
    assert ticket == {
        "ticket": silo.tickets[0],
        "expires_in": 30,
        "max_connection_seconds": 14400,
        "protocol": "silo.events.v2",
    }


async def test_events_ticket_can_name_the_profile_it_acts_as(
    silo: FakeSilo, user_client: SiloClient, viewer: dict[str, Any]
) -> None:
    """A user key may mint for one of its account's profiles."""
    viewer_profile = silo.profiles[viewer["id"]][0]["id"]

    await user_client.events_ticket(profile_id=viewer_profile)

    assert silo.requests[-1].profile_id == viewer_profile
    assert len(silo.tickets) == 1


async def test_an_unscoped_administrator_key_may_not_mint_a_ticket(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """The one thing an unscoped key is refused."""
    with pytest.raises(SiloPermissionError) as raised:
        await admin_client.events_ticket()

    assert raised.value.code == "permission_denied"
    assert silo.tickets == []


@pytest.mark.parametrize(
    ("base", "channels", "expected"),
    [
        (
            "http://silo.test:8096",
            ["sessions", "catalog"],
            "ws://silo.test:8096/api/v2/events/ws?channels=sessions,catalog",
        ),
        (
            "https://example.org/silo/",
            ("sessions",),
            "wss://example.org/silo/api/v2/events/ws?channels=sessions",
        ),
        (
            "https://[2001:db8::1]:8443",
            ["catalog"],
            "wss://[2001:db8::1]:8443/api/v2/events/ws?channels=catalog",
        ),
        (
            "http://silo.test",
            ["odd name", "a&b"],
            "ws://silo.test/api/v2/events/ws?channels=odd%20name,a%26b",
        ),
        ("http://silo.test", [], "ws://silo.test/api/v2/events/ws?channels="),
    ],
)
def test_events_socket_url(base: str, channels: Any, expected: str) -> None:
    """The socket lives under the same base, with ``ws`` for ``http`` and ``wss`` for ``https``."""
    assert offline_client(base).events_socket_url(channels) == expected


async def test_connect_events_offers_the_protocol_and_the_ticket_as_subprotocols(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    """The ticket travels as a subprotocol; the URL holds only the channel selection."""
    ticket = (await monitor_client.events_ticket())["ticket"]

    async with monitor_client.connect_events(ticket, ["sessions", "catalog"]) as socket:
        hello = await socket.receive_json(timeout=5)
        accepted = await silo.wait_for_socket()

        assert socket.protocol == "silo.events.v2"
        assert hello == {
            "type": "hello",
            "available_channels": ["sessions", "catalog", "downloads"],
        }
    await accepted.wait_closed()

    upgrade = silo.requests_to("/events/ws")[-1]
    assert accepted.offered == ("silo.events.v2", f"silo.ticket.{ticket}")
    assert accepted.declared == ("sessions", "catalog")
    assert upgrade.query == {"channels": "sessions,catalog"}
    assert ticket not in upgrade.raw_path
    assert "Authorization" not in upgrade.headers
    assert upgrade.headers["User-Agent"] == "Silomatic"
    assert upgrade.status == 101


async def test_a_ticket_opens_one_socket_only(silo: FakeSilo, monitor_client: SiloClient) -> None:
    """A second handshake with the same ticket is refused, as an aiohttp error."""
    ticket = (await monitor_client.events_ticket())["ticket"]
    async with monitor_client.connect_events(ticket, ["sessions"]):
        pass

    with pytest.raises(aiohttp.WSServerHandshakeError) as raised:
        async with monitor_client.connect_events(ticket, ["sessions"]):
            pass

    assert raised.value.status == 401
    assert len(silo.sockets) == 1


# ---------------------------------------------------------------------- artwork


async def test_fetch_image_downloads_a_relative_link_without_the_key(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """The link carries its own signature, so no credential goes with it."""
    link = silo.add_artwork("posters/granite tide.webp", b"RIFF-fake-webp", "image/webp")

    fetched = await admin_client.fetch_image(link)

    (sent,) = silo.requests
    assert fetched == (b"RIFF-fake-webp", "image/webp")
    assert (sent.method, sent.path) == ("GET", "/artwork/posters/granite tide.webp")
    assert set(sent.query) == {"exp", "sig"}
    assert "Authorization" not in sent.headers
    assert "X-Profile-Id" not in sent.headers
    assert sent.headers["User-Agent"] == "Silomatic"


async def test_fetch_image_adds_the_sub_path_a_relative_link_lacks(
    http: aiohttp.ClientSession,
) -> None:
    """Behind a reverse proxy the server's links start at the API prefix."""
    async with FakeSilo(base_path="/silo") as proxied:
        client = SiloClient(http, proxied.url, proxied.add_key())
        link = proxied.add_artwork("posters/low-water.jpg", b"jpeg-bytes")

        fetched = await client.fetch_image(link)

        assert link.startswith("/api/v2/artwork/")
        assert fetched == (b"jpeg-bytes", "image/jpeg")
        assert proxied.requests[-1].raw_path == "/silo/api/v2/artwork/posters/low-water.jpg"


async def test_fetch_image_downloads_an_absolute_link_from_another_host_without_the_key(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """A link that points elsewhere is followed, and must never receive the key."""
    async with FakeSilo() as elsewhere:
        link = elsewhere.url + elsewhere.add_artwork("posters/low-water.png", b"png", "image/png")

        fetched = await admin_client.fetch_image(link)

        (sent,) = elsewhere.requests
    assert fetched == (b"png", "image/png")
    assert "Authorization" not in sent.headers
    assert silo.requests == []


async def test_fetch_image_follows_a_redirect_to_storage_elsewhere(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """Artwork kept in object storage is served through a redirect."""
    async with FakeSilo() as storage:
        stored = storage.url + storage.add_artwork("b/7f3a.jpg", b"stored", "image/jpeg")
        silo.respond("/artwork/*", status=302, headers={"Location": stored})

        fetched = await admin_client.fetch_image("/api/v2/artwork/posters/x.jpg?exp=1&sig=2")

        hops = [*silo.requests, *storage.requests]
        assert len(hops) == 2
        assert not any("Authorization" in sent.headers for sent in hops)
    assert fetched == (b"stored", "image/jpeg")


@pytest.mark.parametrize(
    ("served", "expected"),
    [
        ("image/png; charset=binary", "image/png"),
        ("IMAGE/PNG", "IMAGE/PNG"),
        (None, "image/jpeg"),
        # Whatever a 200 answer calls itself is passed on.
        ("text/html", "text/html"),
    ],
)
async def test_fetch_image_reports_the_content_type_without_its_parameters(
    silo: FakeSilo, admin_client: SiloClient, served: str | None, expected: str
) -> None:
    """Parameters are cut off, and an answer that names no type is taken for a JPEG."""
    link = silo.add_artwork("posters/x", b"bytes", served)

    assert await admin_client.fetch_image(link) == (b"bytes", expected)


@pytest.mark.parametrize("reference", [None, ""])
async def test_fetch_image_of_no_link_is_none(
    silo: FakeSilo, admin_client: SiloClient, reference: str | None
) -> None:
    """A session without a poster asks the server nothing."""
    assert await admin_client.fetch_image(reference) is None
    assert silo.requests == []


async def test_fetch_image_stops_at_the_size_limit(
    silo: FakeSilo, admin_client: SiloClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An image of exactly the limit is kept; one byte more is refused."""
    monkeypatch.setattr(api, "MAX_IMAGE_BYTES", 1000)
    fits = silo.add_artwork("posters/fits.jpg", b"j" * 1000)
    too_large = silo.add_artwork("posters/too-large.jpg", b"j" * 1001)

    assert await admin_client.fetch_image(fits) == (b"j" * 1000, "image/jpeg")
    with pytest.raises(SiloResponseError, match="the image is too large"):
        await admin_client.fetch_image(too_large)


async def test_fetch_image_raises_the_error_of_a_link_that_does_not_work(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """An expired or forged link is not found; a storage failure is unavailable."""
    link = silo.add_artwork("posters/granite-tide.jpg")

    with pytest.raises(SiloNotFoundError):
        await admin_client.fetch_image(link.replace("sig=", "sig=forged"))
    silo.fail("/artwork/*", 503)
    with pytest.raises(SiloUnavailableError):
        await admin_client.fetch_image(link)


async def test_fetch_image_that_times_out_is_a_connection_error_that_says_so(
    silo: FakeSilo, admin_client: SiloClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The download has the same time limit as a request, and names a timeout the same way."""
    monkeypatch.setattr(api, "DEFAULT_TIMEOUT", 0.05)
    link = silo.add_artwork("posters/granite-tide.jpg")
    silo.stall("/artwork/*")

    with pytest.raises(SiloConnectionError) as raised:
        await admin_client.fetch_image(link)

    assert type(raised.value) is SiloTimeoutError
    assert str(raised.value) == "downloading artwork timed out"


async def test_a_picture_that_cannot_be_fetched_does_not_name_its_signed_link(
    silo: FakeSilo, admin_client: SiloClient, caplog: pytest.LogCaptureFixture
) -> None:
    """The library quotes a link it cannot make sense of. Not even the debug log gets it."""
    caplog.set_level(logging.DEBUG, "custom_components.silomatic")
    link = "http://silo.test:port/poster.jpg?sig=secret"

    with pytest.raises(SiloConnectionError) as raised:
        await admin_client.fetch_image(link)

    assert str(raised.value).startswith("downloading artwork failed: ")
    assert link not in "".join(traceback.format_exception(raised.value))
    assert [record.getMessage() for record in caplog.records] == [str(raised.value)]


@pytest.mark.parametrize(
    ("base", "reference", "expected"),
    [
        ("https://example.org/silo", None, None),
        ("https://example.org/silo", "", None),
        (
            "https://example.org/silo",
            "/api/v2/artwork/k.jpg?exp=1&sig=2",
            "https://example.org/silo/api/v2/artwork/k.jpg?exp=1&sig=2",
        ),
        # A link that already has the sub-path does not get it twice.
        (
            "https://example.org/silo",
            "/silo/api/v2/artwork/k.jpg",
            "https://example.org/silo/api/v2/artwork/k.jpg",
        ),
        # A path that only starts with the same letters is not the sub-path.
        ("https://example.org/silo", "/silox/k.jpg", "https://example.org/silo/silox/k.jpg"),
        (
            "https://example.org/silo",
            "api/v2/artwork/k.jpg",
            "https://example.org/silo/api/v2/artwork/k.jpg",
        ),
        (
            "https://example.org/silo",
            "https://cdn.example.net/k.jpg",
            "https://cdn.example.net/k.jpg",
        ),
        (
            "https://example.org/silo",
            "http://cdn.example.net/k.jpg",
            "http://cdn.example.net/k.jpg",
        ),
        (
            "http://silo.test:8096",
            "/api/v2/artwork/k.jpg",
            "http://silo.test:8096/api/v2/artwork/k.jpg",
        ),
        (
            "http://[2001:db8::1]:8096",
            "/api/v2/artwork/k.jpg",
            "http://[2001:db8::1]:8096/api/v2/artwork/k.jpg",
        ),
        # A reference that names a host but no scheme stays on this server.
        (
            "http://silo.test:8096",
            "//cdn.example.net/k.jpg",
            "http://silo.test:8096//cdn.example.net/k.jpg",
        ),
    ],
)
def test_absolute_url(base: str, reference: str | None, expected: str | None) -> None:
    """A link the API returned is resolved against this server."""
    assert offline_client(base).absolute_url(reference) == expected


# ---------------------------------------------------------------- the operations


async def test_each_read_asks_for_the_operation_the_contract_declares(
    silo: FakeSilo, admin_client: SiloClient, profile_id: str
) -> None:
    """The fake refuses an unknown path and an undeclared parameter, as the server does."""
    library = silo.add_library("Films")
    item = silo.add_item("Granite Tide", library=library)
    silo.add_home_section("Continue watching", [item])
    owner_id = silo.owner["id"]

    assert (await admin_client.sessions_capabilities())["revision"] == "sessions-1"
    assert (await admin_client.command_capabilities())["sequenced_commands"] is True
    assert (await admin_client.events_capabilities())["allowed"] is False
    assert [user["username"] for user in await admin_client.admin_users()] == ["marta"]
    assert [row["name"] for row in await admin_client.admin_user_profiles(owner_id)] == ["Marta"]
    assert await admin_client.admin_devices() == []
    assert (await admin_client.server_status())["restart_required"] is False
    assert (await admin_client.system_resources())["system"]["cores"] == 8
    assert (await admin_client.request_counts())["needs_approval"] == 3
    assert (await admin_client.admin_stats())["total_movies"] == 800
    assert [row["name"] for row in await admin_client.libraries()] == ["Films"]
    assert [row["name"] for row in await admin_client.user_libraries(profile_id)] == ["Films"]
    assert (await admin_client.scan_capabilities())["allowed"] is True
    assert (await admin_client.catalog(profile_id))["total"] == 1
    assert (await admin_client.catalog_item(profile_id, item["content_id"]))["title"] == (
        "Granite Tide"
    )
    sections = await admin_client.home_sections(profile_id, item_limit=5)
    assert [section["title"] for section in sections] == ["Continue watching"]

    assert [(sent.method, sent.path, sent.query, sent.status) for sent in silo.requests] == [
        ("GET", "/admin/sessions/capabilities", {}, 200),
        ("GET", "/admin/sessions/command-capabilities", {}, 200),
        ("GET", "/events/capabilities", {}, 200),
        ("GET", "/admin/users", {"limit": "200"}, 200),
        ("GET", f"/admin/users/{owner_id}/profiles", {}, 200),
        ("GET", "/admin/devices", {"limit": "200"}, 200),
        ("GET", "/admin/server/status", {}, 200),
        ("GET", "/admin/system/resources", {}, 200),
        ("GET", "/admin/requests/counts", {}, 200),
        ("GET", "/admin/stats", {}, 200),
        ("GET", "/libraries", {}, 200),
        ("GET", "/user/libraries", {}, 200),
        ("GET", "/scan/capabilities", {}, 200),
        ("GET", "/catalog", {}, 200),
        ("GET", f"/catalog/items/{item['content_id']}", {}, 200),
        ("GET", "/home/sections", {"item_limit": "5"}, 200),
    ]
    assert [sent.profile_id for sent in silo.requests[-3:]] == [profile_id] * 3


async def test_catalog_sends_its_filters_as_query_parameters(
    silo: FakeSilo, admin_client: SiloClient, profile_id: str
) -> None:
    """Keyword arguments become the query, booleans in lowercase and None left out."""
    films = silo.add_library("Films")
    silo.add_item("Granite Tide", library=films)
    newest = silo.add_item("Low Water", library=films)
    silo.add_item("Harbor Lights", kind="series")

    page = await admin_client.catalog(
        profile_id, type="movie", sort="-added_at", limit=1, skip_total=True, q=None
    )

    sent = silo.requests[-1]
    assert sent.query_items == [
        ("type", "movie"),
        ("sort", "-added_at"),
        ("limit", "1"),
        ("skip_total", "true"),
    ]
    assert sent.profile_id == profile_id
    assert [item["content_id"] for item in page["items"]] == [newest["content_id"]]
    assert (page["total"], page["page"]["has_more"]) == (2, True)


async def test_catalog_item_escapes_the_id_into_one_path_segment(
    silo: FakeSilo, admin_client: SiloClient, profile_id: str
) -> None:
    """An id with a slash or a space still names one item."""
    silo.add_item("Odd One", content_id="tmdb/603 b")

    detail = await admin_client.catalog_item(profile_id, "tmdb/603 b")

    assert silo.requests[-1].raw_path == "/api/v2/catalog/items/tmdb%2F603%20b"
    assert (detail["content_id"], detail["title"]) == ("tmdb/603 b", "Odd One")
    assert detail["user_state"]["played"] is False


async def test_an_id_of_two_dots_leaves_its_path_segment(
    silo: FakeSilo, admin_client: SiloClient, profile_id: str
) -> None:
    """Today's behavior: dots are not escaped, and the URL is resolved before it is sent."""
    with pytest.raises(SiloNotFoundError):
        await admin_client.catalog_item(profile_id, "..")

    assert silo.requests[-1].raw_path == "/api/v2/catalog/"


async def test_a_catalog_request_without_a_profile_is_a_validation_error(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """The catalog is always read as a profile; without one the server refuses."""
    with pytest.raises(SiloApiError) as raised:
        await admin_client.catalog("")

    assert (raised.value.status, raised.value.code) == (422, "validation_failed")
    assert "X-Profile-Id" not in silo.requests[-1].headers


async def test_watched_and_favorite_are_set_and_cleared_with_their_own_methods(
    silo: FakeSilo, admin_client: SiloClient, profile_id: str
) -> None:
    """Watched is POST and DELETE, a favorite PUT and DELETE, each as the profile."""
    content_id = silo.add_item("Granite Tide")["content_id"]
    mark = (silo.owner["id"], profile_id, content_id)

    await admin_client.set_watched(profile_id, content_id, True)
    await admin_client.set_favorite(profile_id, content_id, True)
    assert (silo.watched, silo.favorites) == ({mark}, {mark})
    await admin_client.set_watched(profile_id, content_id, False)
    await admin_client.set_favorite(profile_id, content_id, False)

    assert (silo.watched, silo.favorites) == (set(), set())
    assert [(sent.method, sent.path, sent.profile_id, sent.status) for sent in silo.requests] == [
        ("POST", f"/watched/{content_id}", profile_id, 204),
        ("PUT", f"/favorites/{content_id}", profile_id, 204),
        ("DELETE", f"/watched/{content_id}", profile_id, 204),
        ("DELETE", f"/favorites/{content_id}", profile_id, 204),
    ]


async def test_start_scan_names_the_library(silo: FakeSilo, admin_client: SiloClient) -> None:
    """A scan is queued for one library and the server's answer is returned."""
    library_id = silo.add_library("Films")["id"]

    answer = await admin_client.start_scan(library_id)

    (sent,) = silo.requests
    assert (sent.method, sent.path, sent.body, sent.status) == (
        "POST",
        "/scan",
        {"library_id": library_id},
        202,
    )
    assert answer == {"library_id": library_id, "mode": "library", "status": "accepted"}
    assert silo.scans == [{"library_id": library_id}]


async def test_refresh_metadata_queues_a_job_that_can_be_read_back(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """The mode is quick unless asked otherwise, and the job is the one the server made."""
    library_id = silo.add_library("Films")["id"]

    quick = await admin_client.refresh_metadata(library_id)
    full = await admin_client.refresh_metadata(library_id, mode="full")
    read_back = await admin_client.library_job(full["id"])

    first, second, third = silo.requests
    assert (first.method, first.path) == ("POST", f"/libraries/{library_id}/refresh-metadata")
    assert (first.body, first.status) == ({"mode": "quick"}, 202)
    assert second.body == {"mode": "full"}
    assert (third.method, third.path) == ("GET", f"/library-jobs/{full['id']}")
    assert quick["id"] != full["id"]
    assert read_back == full
    assert (full["kind"], full["state"], full["terminal"]) == ("metadata_refresh", "queued", False)
