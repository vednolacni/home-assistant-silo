"""Route each API call to a credential that may make it.

A Silo API key is either unscoped (everything its owner may do, except opening
the events socket) or scoped to a list of permissions. Full functionality can
therefore need two keys. Instead of asking what kind of key it was given, the
hub probes what each key can actually do and then picks a key per capability.
This module does not import Home Assistant.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
import logging
from typing import Any
import uuid

import aiohttp
from yarl import URL

from .api import (
    API_PREFIX,
    SiloApiError,
    SiloAuthError,
    SiloClient,
    SiloError,
    SiloNotFoundError,
    SiloPermissionError,
    SiloRateLimitError,
    SiloRedirectError,
    SiloResponseError,
    SiloTimeoutError,
    SiloUnavailableError,
)

_LOGGER = logging.getLogger(__name__)

SUPPORTED_API_MAJOR = 2
#: Profiles tried before concluding that a key cannot browse the catalog.
MAX_PROFILE_PROBES = 4
#: What the server reports as its version when the build carries none.
NO_VERSION = "unavailable"
#: Answers to a request without effect that only a key gets which may make it.
_ADMITTED = frozenset({400, 404, 409, 422})
#: What may concern one operation only. A timeout cannot tell an operation that
#: hangs from a host that is gone. A refused connection is not among these and
#: ends every probe; a host that never answers is caught by the reads that take
#: no timeout for an answer, and at the latest by the first read of the sessions.
_OUT_OF_ORDER = (SiloUnavailableError, SiloTimeoutError)


class Capability(StrEnum):
    """Something a credential can do on a server."""

    SESSIONS = "sessions"  # read live playback sessions
    CONTROL = "control"  # pause, resume, stop, message, terminate
    EVENTS = "events"  # open the realtime events socket
    CATALOG = "catalog"  # browse the catalog as a profile
    WATCH = "watch"  # set watched and favorite for a profile
    DIRECTORY = "directory"  # list accounts, profiles and devices
    RESOURCES = "resources"  # host CPU, memory and disks
    STATUS = "status"  # restart state and dependency health
    REQUESTS = "requests"  # media request counters
    STATS = "stats"  # dashboard totals
    LIBRARIES = "libraries"  # administrator library list
    SCAN = "scan"  # start library scans
    REQUEST_DECISIONS = "request_decisions"  # approve and decline media requests
    BACKUPS = "backups"  # read the state of the backups and start one
    ISSUES = "issues"  # counters of the problem reports of viewers
    CALENDAR = "calendar"  # upcoming releases of a profile
    INSIGHTS = "insights"  # watch time and plays per account and profile


class SiloUnsupportedError(SiloError):
    """The address does not answer like a supported Silo server."""


class SiloCapabilityError(SiloError):
    """No configured key may perform the requested operation."""

    def __init__(self, capability: Capability) -> None:
        """Remember which capability is missing."""
        self.capability = capability
        super().__init__(f"No configured API key provides the '{capability.value}' capability")


@dataclass(slots=True)
class KeyAccess:
    """What one API key can do."""

    capabilities: set[Capability] = field(default_factory=set)
    #: Those of them that were not proved, because the operation was out of order.
    assumed: set[Capability] = field(default_factory=set)
    control_actions: tuple[str, ...] = ()
    session_features: dict[str, Any] = field(default_factory=dict)
    account: dict[str, Any] = field(default_factory=dict)
    profiles: list[dict[str, Any]] = field(default_factory=list)
    profile_id: str | None = None

    @property
    def account_id(self) -> str:
        """Id of the account that owns the key, empty when it is not known."""
        return str(self.account.get("id") or "")

    async def grant(self, capability: Capability, probe: Awaitable[bool]) -> None:
        """Add a capability when its probe says so, or fails after admitting the key.

        The server refuses a missing scope or role before the operation runs, so
        a 5xx comes from an operation the key was admitted to, and so may an
        answer that takes too long. What a hub can do without is probed this
        way: one broken service must not keep the rest from loading, and its
        entities recover by themselves once it works again. A key that proved
        the capability goes before one for which it is only assumed.
        """
        try:
            if not await probe:
                return
        except _OUT_OF_ORDER as err:
            _LOGGER.debug("Silo capability probe answered %s; taking it as granted", err)
            self.assumed.add(capability)
        self.capabilities.add(capability)


async def _attempt(call: Awaitable[Any]) -> Any | None:
    """Run one probe. ``None`` means this key cannot use the operation.

    A missing permission, an operation this server build does not have and a
    refused request all mean "not available". An invalid credential and a rate
    limit are raised, because they concern the key as a whole, and so is a
    server failure, because it says nothing about the key.
    """
    try:
        return await call
    except (SiloAuthError, SiloRateLimitError, SiloUnavailableError):
        raise
    except (SiloPermissionError, SiloNotFoundError):
        return None
    except SiloApiError as err:
        _LOGGER.debug("Silo capability probe answered %s", err)
        return None


async def _answers(call: Awaitable[Any]) -> bool:
    """Whether an operation answers this key."""
    return await _attempt(call) is not None


async def _may_control(client: SiloClient) -> bool:
    """Whether this key may command sessions.

    The command document does not tell, because it also answers a key that may
    only watch. So an empty command is sent to a session that does not exist.
    It lacks both members the operation requires, ``command_id`` and
    ``sequence``, and must never carry them: this way nothing can be dispatched.
    """
    try:
        await client.request("POST", f"/admin/sessions/{uuid.uuid4()}/pause", json={})
    except (SiloAuthError, SiloRateLimitError, SiloUnavailableError):
        raise
    except SiloApiError as err:
        return err.status in _ADMITTED
    # The contract has no success for an empty command. A server that gives one
    # did admit the key.
    return True


async def _may_decide_requests(client: SiloClient) -> bool:
    """Whether this key may approve and decline media requests.

    No document tells, because the list also answers a key that may only
    watch. So a request that cannot exist is approved: the server makes up
    numbers for its requests, never a UUID, so nothing can be decided. A key
    without the right is refused before the operation looks for the request.
    """
    try:
        await client.decide_request(str(uuid.uuid4()), "approve")
    except (SiloAuthError, SiloRateLimitError, SiloUnavailableError):
        raise
    except SiloApiError as err:
        return err.status in _ADMITTED
    return True


async def _may_write_state(client: SiloClient, profile_id: str) -> bool:
    """Whether this key may set watched and favorite.

    A key cannot read its own scopes, so it has to try. Taking an item that
    does not exist off the favorites changes nothing, while the scope is
    checked first.
    """
    try:
        await client.set_favorite(profile_id, str(uuid.uuid4()), False)
    except (SiloAuthError, SiloRateLimitError, SiloUnavailableError):
        raise
    except SiloApiError as err:
        return err.status in _ADMITTED
    return True


async def _may_read_insights(client: SiloClient, day: date) -> bool:
    """Whether this key may read the viewing statistics.

    When the document that says whether the server keeps them is out of order,
    the statistics themselves are asked.
    """
    try:
        if not _feature_on(await _attempt(client.insights_capabilities())):
            return False
    except _OUT_OF_ORDER as err:
        _LOGGER.debug("Silo capability probe answered %s; asking the statistics", err)
    return await _answers(client.people_insights(day, "UTC", limit=1))


async def _may_open_events(client: SiloClient) -> bool:
    """Whether the server mints a ticket for this key. An unused one just expires."""
    ticket = await _attempt(client.events_ticket())
    return isinstance(ticket, dict) and bool(ticket.get("ticket"))


def _feature_on(document: Any) -> bool:
    """Read the common ``allowed`` / ``state`` shape of a capability document."""
    if not isinstance(document, dict):
        return False
    if document.get("allowed") is False or document.get("available") is False:
        return False
    return document.get("state", "available") == "available"


def usable_profiles(profiles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Profiles an API key can act as: every one the server lists to it.

    An account key acts as any profile of its account and skips a profile's
    PIN. A key bound to one profile is shown that profile only.
    """
    return [profile for profile in profiles if profile.get("id")]


def profile_names(profiles: list[dict[str, Any]]) -> dict[str, str]:
    """Names of the profiles an API key can act as, by id. A name may be empty."""
    return {str(row["id"]): str(row.get("name") or "").strip() for row in usable_profiles(profiles)}


def find_profile(profiles: list[dict[str, Any]], wanted: str) -> str | None:
    """Id of the profile that somebody names by its id or by its name.

    An id goes before a name, and a name that is spelled exactly like that goes
    before one with other capital letters.
    """
    names = profile_names(profiles)
    if wanted in names:
        return wanted
    folded = wanted.casefold()
    alike = [profile_id for profile_id, name in names.items() if name.casefold() == folded]
    alike.sort(key=lambda profile_id: names[profile_id] != wanted)
    return alike[0] if alike else None


def _profile_order(profiles: list[dict[str, Any]], preferred: str | None) -> list[str]:
    """Profiles to try for catalog requests, best first."""

    def rank(profile: dict[str, Any]) -> tuple[bool, bool]:
        return (str(profile["id"]) != preferred, not profile.get("is_primary"))

    return [str(profile["id"]) for profile in sorted(usable_profiles(profiles), key=rank)]


async def probe_key(client: SiloClient, *, preferred_profile: str | None = None) -> KeyAccess:
    """Find out what a key can do.

    Raises when the key is invalid, when the server cannot be reached, and when
    a read that decides what the integration sets up fails with a server error.
    """
    access = KeyAccess()
    found = access.capabilities

    # The document also answers a key that may read session summaries only, so
    # the list itself has to answer. The document comes first: a server without
    # the feature says so there, while its list fails.
    features = await _attempt(client.sessions_capabilities())
    if (
        _feature_on(features)
        and await _attempt(client.request("GET", "/admin/sessions", params={"limit": 1}))
        is not None
    ):
        found.add(Capability.SESSIONS)
        access.session_features = features

    commands = await _attempt(client.command_capabilities())
    if _feature_on(commands) and await _may_control(client):
        found.add(Capability.CONTROL)
        access.control_actions = tuple(
            action for action in commands.get("actions") or [] if isinstance(action, str)
        )

    # The capability document answers any owner, so only a minted ticket
    # proves that this key may open the socket. When none can be minted right
    # now, the socket loop tries again until it opens.
    if _feature_on(await _attempt(client.events_capabilities())):
        await access.grant(Capability.EVENTS, _may_open_events(client))

    access.account = await _attempt(client.account()) or {}
    access.profiles = await _attempt(client.profiles()) or []
    order = _profile_order(access.profiles, preferred_profile)
    for candidate in order[:MAX_PROFILE_PROBES]:
        if await _attempt(client.catalog(candidate, limit=1, skip_total=True)) is not None:
            access.profile_id = candidate
            found.add(Capability.CATALOG)
            break
    if order:
        await access.grant(
            Capability.WATCH, _may_write_state(client, access.profile_id or order[0])
        )

    optional: tuple[tuple[Capability, Callable[[], Awaitable[Any]]], ...] = (
        (
            Capability.DIRECTORY,
            lambda: client.request("GET", "/admin/users", params={"limit": 1}),
        ),
        (Capability.RESOURCES, client.system_resources),
        (Capability.STATUS, client.server_status),
        (Capability.REQUESTS, client.request_counts),
        (Capability.STATS, client.admin_stats),
        (Capability.LIBRARIES, lambda: client.request("GET", "/libraries")),
        (Capability.ISSUES, client.issue_counts),
        (Capability.BACKUPS, client.backups),
    )
    for capability, call in optional:
        await access.grant(capability, _answers(call()))

    # Not among the reads above: this document says whether the server has the
    # feature switched on, not only whether it answers the key. So a failure
    # leaves nothing to assume, and it ends the probe.
    if _feature_on(await _attempt(client.scan_capabilities())):
        found.add(Capability.SCAN)

    # A server without requests answers the probe as if the key were admitted.
    if Capability.REQUESTS in found:
        await access.grant(Capability.REQUEST_DECISIONS, _may_decide_requests(client))

    # The day does not matter: any day shows whether the key is admitted.
    today = datetime.now(UTC).date()
    await access.grant(Capability.INSIGHTS, _may_read_insights(client, today))
    if access.profile_id is not None:
        await access.grant(
            Capability.CALENDAR,
            _answers(client.release_calendar(access.profile_id, today, today, "UTC")),
        )

    return access


class SiloHub:
    """One Silo server reached through one or two API keys."""

    def __init__(
        self,
        clients: Sequence[SiloClient],
        access: Sequence[KeyAccess],
        *,
        info: dict[str, Any],
        server_id: str | None,
    ) -> None:
        """Bind probed credentials to the server they belong to."""
        self._clients = tuple(clients)
        self._access = tuple(access)
        self.info = info
        self.server_id = server_id
        self._state_listeners: list[Callable[[str, str], None]] = []

    @property
    def url(self) -> str:
        """Address the server answers on, which may differ from the one entered."""
        return self._clients[0].url

    @property
    def server_version(self) -> str | None:
        """Server build identifier."""
        version = self.info.get("server_version")
        return str(version) if version and version != NO_VERSION else None

    async def refresh_info(self) -> bool:
        """Read the server document again. True when the server's version changed."""
        info = await self.any_client.system_info()
        if "api_major" not in info:
            raise SiloResponseError("GET /system/info did not answer like a Silo server")
        before = self.server_version
        self.info = info
        return self.server_version != before

    @property
    def capabilities(self) -> frozenset[Capability]:
        """Everything the configured keys can do together."""
        return frozenset().union(*(access.capabilities for access in self._access))

    def has(self, capability: Capability) -> bool:
        """Whether any configured key provides the capability."""
        return any(capability in access.capabilities for access in self._access)

    def _certain_first(self, capability: Capability, indices: Iterable[int]) -> list[int]:
        """Put the keys for which a capability is only assumed behind the others."""
        return sorted(indices, key=lambda index: capability in self._access[index].assumed)

    def _index(self, capability: Capability) -> int:
        candidates = self._certain_first(
            capability,
            (i for i, access in enumerate(self._access) if capability in access.capabilities),
        )
        if not candidates:
            raise SiloCapabilityError(capability)
        if capability is Capability.EVENTS:
            # Only a monitoring key is given the sessions channel; a plain
            # user key opens the socket too, but hears about the catalog only.
            for index in candidates:
                if Capability.SESSIONS in self._access[index].capabilities:
                    return index
        return candidates[0]

    def client(self, capability: Capability) -> SiloClient:
        """Return a client whose key provides the capability."""
        return self._clients[self._index(capability)]

    def access(self, capability: Capability) -> KeyAccess:
        """Return what the key that provides the capability can do."""
        return self._access[self._index(capability)]

    @property
    def any_client(self) -> SiloClient:
        """A client for operations that need no particular permission."""
        return self._clients[0]

    @property
    def profile_id(self) -> str | None:
        """Profile that acts for catalog and watch-state requests."""
        if not self.has(Capability.CATALOG):
            return None
        return self.access(Capability.CATALOG).profile_id

    @property
    def profiles(self) -> list[dict[str, Any]]:
        """Profiles of the account whose key browses the catalog."""
        if not self.has(Capability.CATALOG):
            return []
        return self.access(Capability.CATALOG).profiles

    @property
    def calendar_is_elsewhere(self) -> bool:
        """Whether the calendars belong to another account than the library.

        True as well when an account is not known. The profiles that were
        chosen for the one must never be taken for profiles of the other.
        """
        if not self.has(Capability.CALENDAR):
            return False
        calendar, library = self.access(Capability.CALENDAR), self.access(Capability.CATALOG)
        if calendar is library:
            return False
        account = calendar.account.get("id")
        return not account or account != library.account.get("id")

    @property
    def can_write_state(self) -> bool:
        """Whether watched and favorite can be set for a profile the hub browses as."""
        return any(
            self._writer(str(profile["id"])) is not None
            for profile in usable_profiles(self.profiles)
        )

    def can_write_state_for(self, profile_id: str) -> bool:
        """Whether watched and favorite can be set for this one profile."""
        return self._writer(profile_id) is not None

    def _writer(self, profile_id: str) -> SiloClient | None:
        """A client whose key may write the watch state of a profile the hub browses as.

        The key that browses comes first, unless its right to write is only
        assumed. Another key takes its place only when it belongs to the same
        account and is shown the profile: a write must never land with somebody
        else.
        """
        if not self.has(Capability.CATALOG):
            return None
        browsing = self._index(Capability.CATALOG)
        account = self._access[browsing].account.get("id")
        others = (index for index in range(len(self._access)) if index != browsing)
        for index in self._certain_first(Capability.WATCH, (browsing, *others)):
            access = self._access[index]
            if (
                Capability.WATCH in access.capabilities
                and (index == browsing or (account and access.account.get("id") == account))
                and any(str(row["id"]) == profile_id for row in usable_profiles(access.profiles))
            ):
                return self._clients[index]
        return None

    def _state_client(self, profile_id: str) -> SiloClient:
        # Without a key that may write, the server's refusal names the reason.
        return self._writer(profile_id) or self.client(Capability.CATALOG)

    def add_state_listener(self, listener: Callable[[str, str], None]) -> Callable[[], None]:
        """Call ``listener(profile_id, content_id)`` after watched or favorite was written.

        Returns a function that removes the listener again.
        """
        self._state_listeners.append(listener)

        def remove() -> None:
            if listener in self._state_listeners:
                self._state_listeners.remove(listener)

        return remove

    async def set_watched(self, profile_id: str, content_id: str, watched: bool) -> None:
        """Mark an item watched or unwatched as a profile."""
        await self._state_client(profile_id).set_watched(profile_id, content_id, watched)
        self._state_written(profile_id, content_id)

    async def set_favorite(self, profile_id: str, content_id: str, favorite: bool) -> None:
        """Add an item to the favorites of a profile or remove it."""
        await self._state_client(profile_id).set_favorite(profile_id, content_id, favorite)
        self._state_written(profile_id, content_id)

    def _state_written(self, profile_id: str, content_id: str) -> None:
        for listener in tuple(self._state_listeners):
            try:
                listener(profile_id, content_id)
            except Exception:
                # The write is done; a listener that fails must not undo it.
                _LOGGER.exception("A listener for watch state failed")

    @property
    def control_actions(self) -> tuple[str, ...]:
        """Session commands the server accepts from the control key."""
        if not self.has(Capability.CONTROL):
            return ()
        return self.access(Capability.CONTROL).control_actions

    @property
    def session_features(self) -> dict[str, Any]:
        """Session row features this server reports."""
        if not self.has(Capability.SESSIONS):
            return {}
        return self.access(Capability.SESSIONS).session_features

    def describe(self) -> dict[str, Any]:
        """Summary without secrets, for diagnostics."""
        return {
            "url": self.url,
            "server_version": self.server_version,
            "server_id": self.server_id,
            "keys": [
                {
                    "capabilities": sorted(capability.value for capability in access.capabilities),
                    "control_actions": list(access.control_actions),
                    "role": access.account.get("role"),
                    "profiles": len(access.profiles),
                }
                for access in self._access
            ],
        }


def _adoptable(url: str, location: str | None) -> str | None:
    """Base address to go on with after ``/system/info`` was redirected.

    Only the step a reverse proxy makes from http to https is taken: same host,
    same path. Anything else could lead a key to a server the user did not name.
    """
    if not location:
        return None
    base = URL(url)
    try:
        target = URL(location)
        origin = target.origin()
    except ValueError:
        return None
    if (
        target.scheme != "https"
        or target.host != base.host
        or target.raw_path != f"{base.raw_path.rstrip('/')}{API_PREFIX}/system/info"
        or target.raw_query_string
    ):
        return None
    return f"{origin}{base.raw_path.rstrip('/')}"


async def _server_info(client: SiloClient) -> dict[str, Any]:
    """Read the server document, or say that this is no supported server."""
    try:
        info = await client.system_info()
    except (SiloRateLimitError, SiloUnavailableError):
        # A server that is starting or overloaded is still a Silo server.
        raise
    except (SiloApiError, SiloResponseError) as err:
        raise SiloUnsupportedError(
            f"The address did not answer like a Silo server ({err})"
        ) from err
    if info.get("api_major") != SUPPORTED_API_MAJOR:
        raise SiloUnsupportedError(f"Unsupported Silo API version: {info.get('api_major')!r}")
    return info


async def build_hub(
    session: aiohttp.ClientSession,
    url: str,
    api_keys: Sequence[str | None],
    *,
    verify_ssl: bool = True,
    preferred_profile: str | None = None,
    user_agent: str = "ha-silo",
) -> SiloHub:
    """Check the server, probe every key and return a ready hub.

    The server document is read without a key, so a redirect shows before any
    key is sent. One from http to https on the same host is adopted, and the
    keys go to the new address only.
    """
    keys = [key.strip() for key in api_keys if key and key.strip()]
    if not keys:
        raise SiloAuthError(401, code="unauthorized", detail="No API key configured")

    def connect(address: str) -> list[SiloClient]:
        return [
            SiloClient(session, address, key, verify_ssl=verify_ssl, user_agent=user_agent)
            for key in dict.fromkeys(keys)
        ]

    clients = connect(url)
    try:
        info = await _server_info(clients[0])
    except SiloRedirectError as err:
        adopted = _adoptable(clients[0].url, err.location)
        if adopted is None:
            raise
        _LOGGER.debug("Silo answers on %s; using that address", adopted)
        clients = connect(adopted)
        info = await _server_info(clients[0])
    identity = await _attempt(clients[0].server_identity()) or {}
    server_id = identity.get("server_id")
    access = [await probe_key(client, preferred_profile=preferred_profile) for client in clients]
    return SiloHub(
        clients,
        access,
        info=info,
        server_id=str(server_id) if server_id else None,
    )
