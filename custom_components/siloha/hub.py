"""Route each API call to a credential that may make it.

A Silo API key is either unscoped (everything its owner may do, except opening
the events socket) or scoped to a list of permissions. Full functionality can
therefore need two keys. Instead of asking what kind of key it was given, the
hub probes what each key can actually do and then picks a key per capability.
This module does not import Home Assistant.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
import logging
from typing import Any

import aiohttp

from .api import (
    SiloApiError,
    SiloAuthError,
    SiloClient,
    SiloError,
    SiloNotFoundError,
    SiloPermissionError,
    SiloRateLimitError,
    SiloResponseError,
)

_LOGGER = logging.getLogger(__name__)

SUPPORTED_API_MAJOR = 2
#: Profiles tried before concluding that a key cannot browse the catalog.
MAX_PROFILE_PROBES = 4


class Capability(StrEnum):
    """Something a credential can do on a server."""

    SESSIONS = "sessions"  # read live playback sessions
    CONTROL = "control"  # pause, resume, stop, message, terminate
    EVENTS = "events"  # open the realtime events socket
    CATALOG = "catalog"  # browse the catalog as a profile
    DIRECTORY = "directory"  # list accounts, profiles and devices
    RESOURCES = "resources"  # host CPU, memory and disks
    STATUS = "status"  # restart state and dependency health
    REQUESTS = "requests"  # media request counters
    STATS = "stats"  # dashboard totals
    LIBRARIES = "libraries"  # administrator library list
    SCAN = "scan"  # start library scans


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
    control_actions: tuple[str, ...] = ()
    session_features: dict[str, Any] = field(default_factory=dict)
    account: dict[str, Any] = field(default_factory=dict)
    profiles: list[dict[str, Any]] = field(default_factory=list)
    profile_id: str | None = None


async def _attempt(call: Awaitable[Any]) -> Any | None:
    """Run one probe. ``None`` means this key cannot use the operation.

    A missing permission, an operation this server build does not have and a
    refused request all mean "not available". An invalid credential and a rate
    limit are raised, because they concern the key as a whole.
    """
    try:
        return await call
    except (SiloAuthError, SiloRateLimitError):
        raise
    except (SiloPermissionError, SiloNotFoundError):
        return None
    except SiloApiError as err:
        _LOGGER.debug("Silo capability probe answered %s", err)
        return None


def _feature_on(document: Any) -> bool:
    """Read the common ``allowed`` / ``state`` shape of a capability document."""
    if not isinstance(document, dict):
        return False
    if document.get("allowed") is False or document.get("available") is False:
        return False
    return document.get("state", "available") == "available"


def usable_profiles(profiles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Profiles an API key can act as: a PIN-locked one needs a proof it cannot give."""
    return [profile for profile in profiles if profile.get("id") and not profile.get("has_pin")]


def _profile_order(profiles: list[dict[str, Any]], preferred: str | None) -> list[str]:
    """Profiles to try for catalog requests, best first."""

    def rank(profile: dict[str, Any]) -> tuple[bool, bool, bool]:
        return (
            str(profile.get("id")) != preferred,
            bool(profile.get("has_pin")),
            not profile.get("is_primary"),
        )

    known = [profile for profile in profiles if profile.get("id")]
    return [str(profile["id"]) for profile in sorted(known, key=rank)]


async def probe_key(client: SiloClient, *, preferred_profile: str | None = None) -> KeyAccess:
    """Find out what a key can do. Raises on an invalid key or no connection."""
    access = KeyAccess()
    found = access.capabilities

    features = await _attempt(client.sessions_capabilities())
    if _feature_on(features):
        found.add(Capability.SESSIONS)
        access.session_features = features

    commands = await _attempt(client.command_capabilities())
    if _feature_on(commands):
        found.add(Capability.CONTROL)
        access.control_actions = tuple(
            action for action in commands.get("actions") or [] if isinstance(action, str)
        )

    # The capability document answers any owner, so only a minted ticket
    # proves that this key may open the socket. An unused ticket just expires.
    if _feature_on(await _attempt(client.events_capabilities())):
        ticket = await _attempt(client.events_ticket())
        if isinstance(ticket, dict) and ticket.get("ticket"):
            found.add(Capability.EVENTS)

    access.account = await _attempt(client.account()) or {}
    access.profiles = await _attempt(client.profiles()) or []
    for candidate in _profile_order(access.profiles, preferred_profile)[:MAX_PROFILE_PROBES]:
        if await _attempt(client.catalog(candidate, limit=1, skip_total=True)) is not None:
            access.profile_id = candidate
            found.add(Capability.CATALOG)
            break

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
    )
    for capability, call in optional:
        if await _attempt(call()) is not None:
            found.add(capability)

    if _feature_on(await _attempt(client.scan_capabilities())):
        found.add(Capability.SCAN)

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

    @property
    def url(self) -> str:
        """Base URL of the server."""
        return self._clients[0].url

    @property
    def server_version(self) -> str | None:
        """Server build identifier."""
        version = self.info.get("server_version")
        return str(version) if version else None

    @property
    def capabilities(self) -> frozenset[Capability]:
        """Everything the configured keys can do together."""
        return frozenset().union(*(access.capabilities for access in self._access))

    def has(self, capability: Capability) -> bool:
        """Whether any configured key provides the capability."""
        return any(capability in access.capabilities for access in self._access)

    def _index(self, capability: Capability) -> int:
        candidates = [
            index for index, access in enumerate(self._access) if capability in access.capabilities
        ]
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


async def build_hub(
    session: aiohttp.ClientSession,
    url: str,
    api_keys: Sequence[str | None],
    *,
    verify_ssl: bool = True,
    preferred_profile: str | None = None,
    user_agent: str = "SiloHA",
) -> SiloHub:
    """Check the server, probe every key and return a ready hub."""
    keys = [key.strip() for key in api_keys if key and key.strip()]
    if not keys:
        raise SiloAuthError(401, code="unauthorized", detail="No API key configured")
    clients = [
        SiloClient(session, url, key, verify_ssl=verify_ssl, user_agent=user_agent)
        for key in dict.fromkeys(keys)
    ]
    try:
        info = await clients[0].system_info()
    except (SiloApiError, SiloResponseError) as err:
        raise SiloUnsupportedError(
            f"The address did not answer like a Silo server ({err})"
        ) from err
    if info.get("api_major") != SUPPORTED_API_MAJOR:
        raise SiloUnsupportedError(f"Unsupported Silo API version: {info.get('api_major')!r}")
    identity = await _attempt(clients[0].server_identity()) or {}
    server_id = identity.get("server_id")
    access = [await probe_key(client, preferred_profile=preferred_profile) for client in clients]
    return SiloHub(
        clients,
        access,
        info=info,
        server_id=str(server_id) if server_id else None,
    )
