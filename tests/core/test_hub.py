"""Tests of the capability probe and of the hub that routes calls to keys."""

from __future__ import annotations

from collections.abc import Callable
import json
from typing import Any, cast

import aiohttp
import pytest

from custom_components.siloha import hub as hub_module
from custom_components.siloha.api import (
    SiloApiError,
    SiloAuthError,
    SiloClient,
    SiloConnectionError,
    SiloError,
    SiloPermissionError,
    SiloRateLimitError,
    SiloResponseError,
)
from custom_components.siloha.hub import (
    MAX_PROFILE_PROBES,
    Capability,
    KeyAccess,
    SiloCapabilityError,
    SiloHub,
    SiloUnsupportedError,
    build_hub,
    probe_key,
    usable_profiles,
)
from tests.fake_silo import MONITOR, MONITOR_SCOPES, FakeSilo

ACTIONS = ("pause", "resume", "stop", "message", "terminate")
#: What a key scoped to monitoring and control can do.
MONITOR_CAPABILITIES = {
    Capability.SESSIONS,
    Capability.CONTROL,
    Capability.EVENTS,
    Capability.DIRECTORY,
    Capability.RESOURCES,
    Capability.STATUS,
    Capability.REQUESTS,
}
#: What an unscoped key of an administrator can do: all but the events socket.
ADMIN_CAPABILITIES = set(Capability) - {Capability.EVENTS}
#: What a user's key scoped to ``catalog:read`` can do.
USER_CAPABILITIES = {Capability.CATALOG, Capability.EVENTS}


def names(capabilities: set[Capability]) -> list[str]:
    """Capability values the way ``describe()`` lists them."""
    return sorted(capability.value for capability in capabilities)


def catalog_probes(silo: FakeSilo) -> list[str | None]:
    """The profile each catalog request acted as, in the order they were made."""
    return [sent.profile_id for sent in silo.requests_to("/catalog")]


@pytest.fixture
def owner_profile(silo: FakeSilo) -> str:
    """Id of the owner's only profile."""
    return silo.profiles[silo.owner["id"]][0]["id"]


@pytest.fixture
def viewer_profile(silo: FakeSilo, viewer: dict[str, Any]) -> str:
    """Id of the ordinary account's only profile."""
    return silo.profiles[viewer["id"]][0]["id"]


@pytest.fixture
def family(silo: FakeSilo) -> dict[str, Any]:
    """An ordinary account that has no profiles yet."""
    return silo.add_user("family")


# -------------------------------------------------------------------- probe_key


async def test_a_monitoring_key_watches_and_controls_playback(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    """Sessions, commands, the socket and the administrator reads its scope admits."""
    access = await probe_key(monitor_client)

    assert access.capabilities == MONITOR_CAPABILITIES
    assert access.control_actions == ACTIONS
    assert access.session_features == {**silo.session_features, "allowed": True}
    # The monitoring scopes do not admit the account reads.
    assert (access.account, access.profiles, access.profile_id) == ({}, [], None)


async def test_the_probe_only_reads_and_mints_one_ticket(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    """Every request of a probe, in order. The unused ticket just expires."""
    await probe_key(monitor_client)

    assert [(sent.method, sent.path, sent.query) for sent in silo.requests] == [
        ("GET", "/admin/sessions/capabilities", {}),
        ("GET", "/admin/sessions/command-capabilities", {}),
        ("GET", "/events/capabilities", {}),
        ("POST", "/events/ws-ticket", {}),
        ("GET", "/account/me", {}),
        ("GET", "/profiles", {}),
        ("GET", "/admin/users", {"limit": "1"}),
        ("GET", "/admin/system/resources", {}),
        ("GET", "/admin/server/status", {}),
        ("GET", "/admin/requests/counts", {}),
        ("GET", "/admin/stats", {}),
        ("GET", "/libraries", {}),
        ("GET", "/scan/capabilities", {}),
    ]
    assert all(sent.text == "" for sent in silo.requests)
    assert len(silo.tickets) == 1
    assert silo.sockets == []


async def test_an_unscoped_administrator_key_does_everything_but_open_the_socket(
    silo: FakeSilo, admin_client: SiloClient, owner_profile: str
) -> None:
    """Statistics, libraries, scans and the catalog, but no events."""
    access = await probe_key(admin_client)

    assert access.capabilities == ADMIN_CAPABILITIES
    assert access.control_actions == ACTIONS
    assert (access.account["username"], access.account["role"]) == ("marta", "admin")
    assert access.profiles == silo.profiles[silo.owner["id"]]
    assert access.profile_id == owner_profile
    catalog = silo.requests_to("/catalog")
    assert [(sent.query, sent.profile_id) for sent in catalog] == [
        ({"limit": "1", "skip_total": "true"}, owner_profile)
    ]
    # The capability document already says no, so no ticket is asked for.
    assert silo.requests_to("/events/ws-ticket") == []


async def test_a_plain_user_key_browses_the_catalog_and_opens_the_socket(
    silo: FakeSilo, user_client: SiloClient, viewer: dict[str, Any], viewer_profile: str
) -> None:
    """A key scoped to ``catalog:read`` reads the catalog and hears about its changes."""
    access = await probe_key(user_client)

    assert access.capabilities == USER_CAPABILITIES
    assert (access.control_actions, access.session_features) == ((), {})
    assert (access.account["username"], access.account["role"]) == ("ines", "user")
    assert access.profiles == silo.profiles[viewer["id"]]
    assert access.profile_id == viewer_profile


async def test_the_key_the_integration_creates_does_all_but_administer(
    silo: FakeSilo, make_client: Callable[..., SiloClient], owner_profile: str
) -> None:
    """Monitoring and control scopes with the user scopes of the catalog and watch state."""
    scopes = (*MONITOR_SCOPES, "catalog:read", "watch:read", "watch:write")

    access = await probe_key(make_client(silo.add_key(scopes=scopes)))

    assert access.capabilities == MONITOR_CAPABILITIES | {Capability.CATALOG}
    assert access.account["role"] == "admin"
    assert access.profile_id == owner_profile


async def test_an_unscoped_key_of_an_ordinary_account_only_browses_the_catalog(
    silo: FakeSilo, make_client: Callable[..., SiloClient], viewer: dict[str, Any]
) -> None:
    """Without the administrator role there is nothing to monitor, and no scope opens the socket."""
    access = await probe_key(make_client(silo.add_key(user=viewer)))

    assert access.capabilities == {Capability.CATALOG}


async def test_a_key_scoped_to_libraries_is_good_for_nothing(
    silo: FakeSilo, make_client: Callable[..., SiloClient], viewer: dict[str, Any]
) -> None:
    """A valid key that may do none of the things the integration needs."""
    access = await probe_key(make_client(silo.add_key(user=viewer, scopes=("libraries:read",))))

    assert access == KeyAccess()
    assert catalog_probes(silo) == []
    assert all(sent.status in (200, 403) for sent in silo.requests)


async def test_a_key_that_reads_the_account_but_not_the_catalog_has_no_capability(
    silo: FakeSilo,
    make_client: Callable[..., SiloClient],
    viewer: dict[str, Any],
    viewer_profile: str,
) -> None:
    """Knowing the profiles is not enough: the catalog must answer for one of them."""
    access = await probe_key(make_client(silo.add_key(user=viewer, scopes=("watch:write",))))

    assert access.capabilities == set()
    assert access.account["username"] == "ines"
    assert [profile["id"] for profile in access.profiles] == [viewer_profile]
    assert access.profile_id is None
    assert catalog_probes(silo) == [viewer_profile]


async def test_a_monitoring_key_of_an_account_that_is_no_administrator_is_good_for_nothing(
    silo: FakeSilo, make_client: Callable[..., SiloClient], viewer: dict[str, Any]
) -> None:
    """The scopes name administrator operations, which need an administrator behind them."""
    access = await probe_key(make_client(silo.add_key(user=viewer, scopes=MONITOR_SCOPES)))

    assert access == KeyAccess()
    assert silo.requests_to("/events/ws-ticket") == []


async def test_control_is_read_from_the_document_not_from_a_command(
    silo: FakeSilo, make_client: Callable[..., SiloClient]
) -> None:
    """Today's behavior: a key that only watches gets control, and its commands are refused."""
    client = make_client(silo.add_key(scopes=(MONITOR,)))
    session_id = silo.add_session()["session_id"]

    access = await probe_key(client)

    # The monitoring scope admits the read of the command document, and the
    # probe sends no command, so it cannot tell that the scope is missing.
    assert access.capabilities == MONITOR_CAPABILITIES
    assert access.control_actions == ACTIONS
    with pytest.raises(SiloPermissionError):
        await client.session_command(session_id, "pause")


async def test_a_command_document_that_does_not_allow_the_caller_is_no_control(
    silo: FakeSilo, make_client: Callable[..., SiloClient]
) -> None:
    """A server that tells a watching key ``allowed: false`` is believed."""
    silo.respond(
        "/admin/sessions/command-capabilities", {**silo.command_features, "allowed": False}
    )

    access = await probe_key(make_client(silo.add_key(scopes=(MONITOR,))))

    assert access.capabilities == MONITOR_CAPABILITIES - {Capability.CONTROL}
    assert access.control_actions == ()


@pytest.mark.parametrize(
    ("attribute", "capability"),
    [
        ("session_features", Capability.SESSIONS),
        ("command_features", Capability.CONTROL),
        ("events_features", Capability.EVENTS),
        ("scan_features", Capability.SCAN),
    ],
)
@pytest.mark.parametrize("state", ["disabled", "not_configured", "unsupported"])
async def test_a_feature_the_server_has_switched_off_is_no_capability(
    silo: FakeSilo,
    admin_client: SiloClient,
    monitor_client: SiloClient,
    attribute: str,
    capability: Capability,
    state: str,
) -> None:
    """Only ``available`` counts, and the other capabilities are not touched."""
    getattr(silo, attribute)["state"] = state

    admin = await probe_key(admin_client)
    monitor = await probe_key(monitor_client)

    assert admin.capabilities == ADMIN_CAPABILITIES - {capability}
    assert monitor.capabilities == MONITOR_CAPABILITIES - {capability}
    if capability is Capability.EVENTS:
        assert silo.requests_to("/events/ws-ticket") == []
    if capability is Capability.CONTROL:
        assert (admin.control_actions, monitor.control_actions) == ((), ())


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        ({"allowed": True, "available": True, "state": "available"}, True),
        ({"state": "available"}, True),
        # A document that says nothing at all counts as available.
        ({}, True),
        ({"allowed": False, "state": "available"}, False),
        ({"available": False, "state": "available"}, False),
        ({"allowed": True, "state": "disabled"}, False),
        ({"state": "not_configured"}, False),
        ({"state": None}, False),
        (None, False),
        ([], False),
        ("available", False),
    ],
)
def test_feature_on_reads_the_common_shape_of_a_capability_document(
    document: Any, expected: bool
) -> None:
    """``allowed`` and ``available`` may veto; ``state`` must be available when present."""
    assert hub_module._feature_on(document) is expected


async def test_control_actions_keeps_only_the_names(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    """The actions are the server's list, in its order, without anything that is not text."""
    silo.command_features["actions"] = ["pause", 7, None, "stop", ["message"]]

    assert (await probe_key(monitor_client)).control_actions == ("pause", "stop")


async def test_a_server_that_lists_no_actions_still_has_control(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    """An older server does not name its actions; the callers then assume the basic four."""
    del silo.command_features["actions"]

    access = await probe_key(monitor_client)

    assert Capability.CONTROL in access.capabilities
    assert access.control_actions == ()


# ----------------------------------------------------------------------- events


async def test_events_needs_a_ticket_that_can_really_be_minted(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """The capability document answers any owner, so only the mint tells."""
    silo.respond("/events/capabilities", {**silo.events_features, "allowed": True})

    access = await probe_key(admin_client)

    assert access.capabilities == ADMIN_CAPABILITIES
    assert [sent.status for sent in silo.requests_to("/events/ws-ticket")] == [403]


@pytest.mark.parametrize("answer", [{}, {"ticket": ""}, {"ticket": None}, ["ticket"]])
async def test_events_needs_a_ticket_in_the_answer(
    silo: FakeSilo, monitor_client: SiloClient, answer: Any
) -> None:
    """A mint that answers without a ticket opens no socket."""
    silo.respond("/events/ws-ticket", answer)

    access = await probe_key(monitor_client)

    assert access.capabilities == MONITOR_CAPABILITIES - {Capability.EVENTS}


# ---------------------------------------------------------------- profile choice


async def test_the_primary_profile_is_tried_first(
    silo: FakeSilo, make_client: Callable[..., SiloClient], family: dict[str, Any]
) -> None:
    """Wherever it stands in the list, the primary profile is the default."""
    silo.add_profile("Guest", user=family, is_primary=False)
    main = silo.add_profile("Main", user=family, is_primary=True)
    silo.add_profile("Kids", user=family, is_child=True)

    access = await probe_key(make_client(silo.add_key(user=family)))

    assert access.profile_id == main["id"]
    assert catalog_probes(silo) == [main["id"]]
    assert len(access.profiles) == 3


async def test_the_preferred_profile_is_tried_before_the_primary_one(
    silo: FakeSilo, make_client: Callable[..., SiloClient], family: dict[str, Any]
) -> None:
    """The profile the user chose wins when the key can act as it."""
    silo.add_profile("Main", user=family)
    guest = silo.add_profile("Guest", user=family)

    access = await probe_key(make_client(silo.add_key(user=family)), preferred_profile=guest["id"])

    assert access.profile_id == guest["id"]
    assert catalog_probes(silo) == [guest["id"]]


async def test_a_preferred_profile_that_is_gone_gives_way_to_the_primary_one(
    silo: FakeSilo, make_client: Callable[..., SiloClient], family: dict[str, Any]
) -> None:
    """A profile deleted since it was chosen is not asked for."""
    main = silo.add_profile("Main", user=family)
    silo.add_profile("Guest", user=family)

    access = await probe_key(
        make_client(silo.add_key(user=family)), preferred_profile="profile-deleted"
    )

    assert access.profile_id == main["id"]
    assert catalog_probes(silo) == [main["id"]]


async def test_a_profile_with_a_pin_is_tried_after_those_without(
    silo: FakeSilo, make_client: Callable[..., SiloClient], family: dict[str, Any]
) -> None:
    """A locked primary profile stands behind an open one."""
    silo.add_profile("Parents", user=family, has_pin=True)
    kids = silo.add_profile("Kids", user=family)

    access = await probe_key(make_client(silo.add_key(user=family)))

    assert access.profile_id == kids["id"]
    assert catalog_probes(silo) == [kids["id"]]


async def test_a_locked_profile_is_used_where_the_key_may_act_as_it(
    silo: FakeSilo, make_client: Callable[..., SiloClient], family: dict[str, Any]
) -> None:
    """The contract lets an account key act as a PIN-protected profile without proof."""
    parents = silo.add_profile("Parents", user=family, has_pin=True)

    access = await probe_key(make_client(silo.add_key(user=family)))

    assert Capability.CATALOG in access.capabilities
    assert access.profile_id == parents["id"]
    # Today's behavior: the profile the probe just proved to work is not
    # among the ones the options offer.
    assert usable_profiles(access.profiles) == []


async def test_a_server_that_asks_for_the_pin_leaves_a_locked_account_without_catalog(
    silo: FakeSilo, make_client: Callable[..., SiloClient], family: dict[str, Any]
) -> None:
    """Where a locked profile needs its proof, a key cannot browse as it."""
    silo.keys_skip_pin = False
    parents = silo.add_profile("Parents", user=family, has_pin=True)
    grandparents = silo.add_profile("Grandparents", user=family, has_pin=True)

    access = await probe_key(make_client(silo.add_key(user=family)))

    assert access.capabilities == set()
    assert access.profile_id is None
    assert catalog_probes(silo) == [parents["id"], grandparents["id"]]
    assert [sent.status for sent in silo.requests_to("/catalog")] == [403, 403]


async def test_a_locked_preferred_profile_gives_way_where_the_server_asks_for_its_pin(
    silo: FakeSilo, make_client: Callable[..., SiloClient], family: dict[str, Any]
) -> None:
    """The preferred profile is tried first even when locked, then the open ones."""
    silo.keys_skip_pin = False
    kids = silo.add_profile("Kids", user=family)
    parents = silo.add_profile("Parents", user=family, has_pin=True)

    access = await probe_key(
        make_client(silo.add_key(user=family)), preferred_profile=parents["id"]
    )

    assert access.profile_id == kids["id"]
    assert catalog_probes(silo) == [parents["id"], kids["id"]]


async def test_the_catalog_probe_stops_after_four_profiles(
    silo: FakeSilo, make_client: Callable[..., SiloClient], family: dict[str, Any]
) -> None:
    """A large household is not asked about one profile after the other without end."""
    ids = [silo.add_profile(f"Profile {number}", user=family)["id"] for number in range(1, 7)]
    silo.fail("/catalog", 403)

    access = await probe_key(make_client(silo.add_key(user=family)))

    assert MAX_PROFILE_PROBES == 4
    assert catalog_probes(silo) == ids[:4]
    assert Capability.CATALOG not in access.capabilities
    assert access.profile_id is None
    assert len(access.profiles) == 6


async def test_the_first_profile_whose_catalog_answers_is_chosen(
    silo: FakeSilo, make_client: Callable[..., SiloClient], family: dict[str, Any]
) -> None:
    """The fourth candidate is still within the limit."""
    ids = [silo.add_profile(f"Profile {number}", user=family)["id"] for number in range(1, 7)]
    silo.fail("/catalog", 403, times=3)

    access = await probe_key(make_client(silo.add_key(user=family)))

    assert access.profile_id == ids[3]
    assert catalog_probes(silo) == ids[:4]
    assert Capability.CATALOG in access.capabilities


async def test_profile_rows_without_an_id_are_not_tried(
    silo: FakeSilo, admin_client: SiloClient, owner_profile: str
) -> None:
    """A row that names no profile cannot be acted as."""
    silo.respond(
        "/profiles",
        {"items": [{"name": "Ghost"}, {"id": ""}, {"id": owner_profile, "name": "Marta"}]},
    )

    access = await probe_key(admin_client)

    assert access.profile_id == owner_profile
    assert catalog_probes(silo) == [owner_profile]


def test_usable_profiles_leaves_out_locked_profiles_and_rows_without_an_id() -> None:
    """The profiles offered for selection: those with an id and without a PIN."""
    opened = {"id": "p-1", "name": "Kids", "has_pin": False}
    unmarked = {"id": "p-3", "name": "Guest"}
    profiles = [opened, {"id": "p-2", "has_pin": True}, {"name": "Ghost"}, {"id": ""}, unmarked]

    assert usable_profiles(profiles) == [opened, unmarked]
    assert usable_profiles([]) == []


# ------------------------------------------------------------- errors in a probe


async def test_an_unknown_key_ends_the_probe_with_an_auth_error(
    silo: FakeSilo, make_client: Callable[..., SiloClient]
) -> None:
    """The first refusal of the credential is enough."""
    with pytest.raises(SiloAuthError) as raised:
        await probe_key(make_client("sa_fake_never_issued"))

    assert raised.value.status == 401
    assert len(silo.requests) == 1


async def test_a_key_revoked_in_the_middle_of_a_probe_is_an_auth_error(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """A 401 concerns the key as a whole, whichever read met it."""
    silo.fail("/profiles", 401)

    with pytest.raises(SiloAuthError):
        await probe_key(admin_client)

    assert silo.requests[-1].path == "/profiles"


@pytest.mark.parametrize(
    "path", ["/admin/sessions/capabilities", "/events/ws-ticket", "/catalog", "/admin/stats"]
)
async def test_a_rate_limit_ends_the_probe_and_is_passed_on(
    silo: FakeSilo, make_client: Callable[..., SiloClient], path: str
) -> None:
    """A throttled probe must not be read as a key without permissions."""
    key = silo.add_key(scopes=(*MONITOR_SCOPES, "catalog:read"))
    silo.rate_limit(path, retry_after=30)

    with pytest.raises(SiloRateLimitError) as raised:
        await probe_key(make_client(key))

    assert raised.value.retry_after == 30
    assert silo.requests[-1].path == path


@pytest.mark.parametrize("status", [400, 403, 404, 409, 422, 500, 503])
async def test_any_other_error_costs_only_the_capability_that_was_asked_for(
    silo: FakeSilo, admin_client: SiloClient, status: int
) -> None:
    """A refusal, a missing operation and a server error all mean "not available"."""
    silo.fail("/admin/system/resources", status)

    access = await probe_key(admin_client)

    assert access.capabilities == ADMIN_CAPABILITIES - {Capability.RESOURCES}


async def test_a_connection_that_fails_ends_the_probe(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """A server that went away says nothing about the key."""
    silo.drop("/admin/server/status")

    with pytest.raises(SiloConnectionError):
        await probe_key(admin_client)

    assert silo.requests[-1].path == "/admin/server/status"


async def test_an_answer_that_is_not_json_ends_the_probe(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """Today's behavior: one web page among the answers fails the whole probe."""
    silo.respond("/admin/stats", "<html><body>Dashboard</body></html>")

    with pytest.raises(SiloResponseError):
        await probe_key(admin_client)


# -------------------------------------------------------------------- build_hub


async def test_build_hub_reads_the_server_documents_and_probes_the_key(
    silo: FakeSilo, http: aiohttp.ClientSession, monitor_key: str
) -> None:
    """One key: the hub knows the server and what the key can do."""
    hub = await build_hub(http, f"{silo.url}/api/v2/", [monitor_key])

    assert hub.url == silo.url
    assert hub.info == silo.system_info
    assert (hub.server_version, hub.server_id) == ("1.0.0-fake", "silo-fake-7d1c2b")
    assert hub.capabilities == frozenset(MONITOR_CAPABILITIES)
    assert hub.has(Capability.SESSIONS)
    assert not hub.has(Capability.CATALOG)
    assert hub.control_actions == ACTIONS
    assert hub.session_features == {**silo.session_features, "allowed": True}
    assert (hub.profile_id, hub.profiles) == (None, [])
    assert hub.any_client is hub.client(Capability.SESSIONS)
    # The server documents are read before any key is sent.
    assert [(sent.path, sent.bearer) for sent in silo.requests[:3]] == [
        ("/system/info", None),
        ("/system/identity", None),
        ("/admin/sessions/capabilities", monitor_key),
    ]


@pytest.mark.parametrize("administrator_first", [True, False])
async def test_two_keys_cover_everything_and_each_call_goes_to_a_key_that_may_make_it(
    silo: FakeSilo,
    http: aiohttp.ClientSession,
    admin_key: str,
    monitor_key: str,
    owner_profile: str,
    administrator_first: bool,
) -> None:
    """A capability goes to the first key that has it, in the order the keys were given."""
    keys = [admin_key, monitor_key] if administrator_first else [monitor_key, admin_key]

    hub = await build_hub(http, silo.url, keys)

    assert hub.capabilities == frozenset(Capability)
    shared = MONITOR_CAPABILITIES - {Capability.EVENTS}
    expected = dict.fromkeys(ADMIN_CAPABILITIES, admin_key)
    expected[Capability.EVENTS] = monitor_key
    if not administrator_first:
        expected.update(dict.fromkeys(shared, monitor_key))
    calls: dict[Capability, Callable[[SiloClient], Any]] = {
        Capability.SESSIONS: lambda client: client.sessions(),
        Capability.CONTROL: lambda client: client.command_capabilities(),
        Capability.EVENTS: lambda client: client.events_ticket(),
        Capability.CATALOG: lambda client: client.catalog(hub.profile_id or "", limit=1),
        Capability.DIRECTORY: lambda client: client.admin_devices(),
        Capability.RESOURCES: lambda client: client.system_resources(),
        Capability.STATUS: lambda client: client.server_status(),
        Capability.REQUESTS: lambda client: client.request_counts(),
        Capability.STATS: lambda client: client.admin_stats(),
        Capability.LIBRARIES: lambda client: client.libraries(),
        Capability.SCAN: lambda client: client.scan_capabilities(),
    }
    used: dict[Capability, str | None] = {}
    for capability, call in calls.items():
        await call(hub.client(capability))
        assert silo.requests[-1].status == 200, capability
        used[capability] = silo.requests[-1].bearer

    assert used == expected
    assert hub.profile_id == owner_profile
    assert hub.any_client is hub.client(Capability.SESSIONS)


async def test_events_goes_to_the_key_that_also_reads_sessions(
    silo: FakeSilo,
    http: aiohttp.ClientSession,
    user_key: str,
    monitor_key: str,
    viewer: dict[str, Any],
    viewer_profile: str,
) -> None:
    """A user key opens the socket too, but only a monitoring key hears about sessions."""
    hub = await build_hub(http, silo.url, [user_key, monitor_key])

    await hub.client(Capability.EVENTS).events_ticket()
    assert silo.requests[-1].bearer == monitor_key
    await hub.client(Capability.CATALOG).catalog(viewer_profile, limit=1)
    assert silo.requests[-1].bearer == user_key
    assert hub.access(Capability.EVENTS).capabilities == MONITOR_CAPABILITIES
    assert hub.access(Capability.CATALOG).capabilities == USER_CAPABILITIES
    # What the hub reports comes from the key that provides it.
    assert hub.profile_id == viewer_profile
    assert hub.profiles == silo.profiles[viewer["id"]]
    assert hub.control_actions == ACTIONS
    assert hub.session_features["revision"] == "sessions-1"


async def test_events_goes_to_a_user_key_when_no_key_has_both(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str, user_key: str
) -> None:
    """Sessions come from the administrator key, and the socket from the only key that opens it."""
    hub = await build_hub(http, silo.url, [admin_key, user_key])

    await hub.client(Capability.EVENTS).events_ticket()
    assert (silo.requests[-1].bearer, silo.requests[-1].status) == (user_key, 200)
    await hub.client(Capability.SESSIONS).sessions()
    assert silo.requests[-1].bearer == admin_key
    # Both keys browse the catalog; the first one given does it.
    await hub.client(Capability.CATALOG).catalog(hub.profile_id or "", limit=1)
    assert silo.requests[-1].bearer == admin_key


def test_the_routing_rule_on_its_own() -> None:
    """First key with the capability, except events, which wants sessions beside it."""
    first, second, third = (
        SiloClient(cast(aiohttp.ClientSession, None), "http://silo.test", f"sa_fake_{number}")
        for number in range(3)
    )
    hub = SiloHub(
        [first, second, third],
        [
            KeyAccess(capabilities={Capability.EVENTS, Capability.CATALOG}, profile_id="p-1"),
            KeyAccess(capabilities={Capability.EVENTS, Capability.SESSIONS}),
            KeyAccess(capabilities={Capability.SESSIONS, Capability.STATS}),
        ],
        info={},
        server_id=None,
    )

    assert hub.client(Capability.EVENTS) is second
    assert hub.client(Capability.SESSIONS) is second
    assert hub.client(Capability.CATALOG) is first
    assert hub.client(Capability.STATS) is third
    assert hub.any_client is first
    assert hub.capabilities == {
        Capability.EVENTS,
        Capability.CATALOG,
        Capability.SESSIONS,
        Capability.STATS,
    }
    assert (hub.profile_id, hub.server_version, hub.server_id) == ("p-1", None, None)
    with pytest.raises(SiloCapabilityError):
        hub.client(Capability.SCAN)


async def test_keys_are_trimmed_and_a_repeated_key_is_probed_once(
    silo: FakeSilo, http: aiohttp.ClientSession, monitor_key: str
) -> None:
    """Whitespace from a pasted key is dropped, and so are empty entries."""
    hub = await build_hub(http, silo.url, [f"  {monitor_key}\n", None, "", "   ", monitor_key])

    assert len(hub.describe()["keys"]) == 1
    assert len(silo.requests_to("/admin/sessions/capabilities")) == 1
    assert {sent.bearer for sent in silo.requests} == {None, monitor_key}


@pytest.mark.parametrize("keys", [[], [None], ["", "   ", None]])
async def test_build_hub_without_a_key_is_an_auth_error_before_any_request(
    silo: FakeSilo, http: aiohttp.ClientSession, keys: list[str | None]
) -> None:
    """No key at all is the same error as a refused one."""
    with pytest.raises(SiloAuthError) as raised:
        await build_hub(http, silo.url, keys)

    assert str(raised.value) == "HTTP 401: unauthorized: No API key configured"
    assert silo.requests == []


async def test_build_hub_refuses_an_address_that_is_not_one(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str
) -> None:
    """A malformed address is a ValueError, as from the client."""
    with pytest.raises(ValueError, match="unsupported URL"):
        await build_hub(http, "ftp://silo.test", [admin_key])

    assert silo.requests == []


async def test_an_address_that_answers_with_a_web_page_is_not_a_silo_server(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str
) -> None:
    """Another web server at the address is told apart before any key is sent."""
    silo.respond("/system/info", "<html><body>Welcome to nginx!</body></html>")

    with pytest.raises(SiloUnsupportedError) as raised:
        await build_hub(http, silo.url, [admin_key])

    assert str(raised.value) == (
        "The address did not answer like a Silo server (GET /system/info did not answer with JSON)"
    )
    assert isinstance(raised.value.__cause__, SiloResponseError)
    assert isinstance(raised.value, SiloError)
    assert not isinstance(raised.value, SiloConnectionError)
    assert [(sent.path, sent.bearer) for sent in silo.requests] == [("/system/info", None)]


@pytest.mark.parametrize("status", [401, 403, 404, 429, 500, 503])
async def test_an_address_that_refuses_the_server_document_is_not_a_silo_server(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str, status: int
) -> None:
    """Today every error status reads as "not Silo", a 503 of a starting server included."""
    silo.fail("/system/info", status)

    with pytest.raises(SiloUnsupportedError) as raised:
        await build_hub(http, silo.url, [admin_key])

    cause = raised.value.__cause__
    assert isinstance(cause, SiloApiError)
    assert cause.status == status
    assert str(raised.value) == f"The address did not answer like a Silo server ({cause})"
    assert len(silo.requests) == 1


@pytest.mark.parametrize("major", [1, 3, "2", 2.5, None])
async def test_a_server_with_another_api_major_is_unsupported(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str, major: Any
) -> None:
    """Only version 2 of the API is spoken, and nothing is probed on another."""
    silo.system_info["api_major"] = major

    with pytest.raises(SiloUnsupportedError) as raised:
        await build_hub(http, silo.url, [admin_key])

    assert str(raised.value) == f"Unsupported Silo API version: {major!r}"
    assert len(silo.requests) == 1


async def test_a_server_document_without_an_api_major_is_unsupported(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str
) -> None:
    """JSON that is not Silo's server document is not a supported server."""
    silo.respond("/system/info", {"name": "Some other service", "version": "9.1"})

    with pytest.raises(SiloUnsupportedError, match="Unsupported Silo API version: None"):
        await build_hub(http, silo.url, [admin_key])


async def test_a_server_that_cannot_be_reached_is_a_connection_error(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str
) -> None:
    """No answer is not "unsupported": the caller tries again later."""
    silo.drop("/system/info")

    with pytest.raises(SiloConnectionError) as raised:
        await build_hub(http, silo.url, [admin_key])

    assert type(raised.value) is SiloConnectionError


@pytest.mark.parametrize("status", [403, 404, 500])
async def test_a_server_without_an_identity_document_still_gets_a_hub(
    silo: FakeSilo, http: aiohttp.ClientSession, monitor_key: str, status: int
) -> None:
    """The stable id is optional; the hub is built without it."""
    silo.fail("/system/identity", status)

    hub = await build_hub(http, silo.url, [monitor_key])

    assert hub.server_id is None
    assert hub.capabilities == frozenset(MONITOR_CAPABILITIES)


@pytest.mark.parametrize(
    ("identity", "expected"),
    [({"server_id": 4711}, "4711"), ({"server_id": ""}, None), ({}, None), (["x"], None)],
)
async def test_the_server_id_is_text_or_nothing(
    silo: FakeSilo,
    http: aiohttp.ClientSession,
    monitor_key: str,
    identity: Any,
    expected: str | None,
) -> None:
    """Whatever the identity document holds, the id is a string or None."""
    silo.respond("/system/identity", identity)

    assert (await build_hub(http, silo.url, [monitor_key])).server_id == expected


@pytest.mark.parametrize(("version", "expected"), [("", None), (None, None), (7, "7")])
async def test_the_server_version_is_text_or_nothing(
    silo: FakeSilo,
    http: aiohttp.ClientSession,
    monitor_key: str,
    version: Any,
    expected: str | None,
) -> None:
    """A server that does not name its build has no version."""
    silo.system_info["server_version"] = version

    assert (await build_hub(http, silo.url, [monitor_key])).server_version == expected


async def test_build_hub_with_an_unknown_key_is_an_auth_error(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str
) -> None:
    """One refused key fails the hub, whichever place it has."""
    with pytest.raises(SiloAuthError):
        await build_hub(http, silo.url, ["sa_fake_never_issued"])
    with pytest.raises(SiloAuthError):
        await build_hub(http, silo.url, [admin_key, "sa_fake_never_issued"])

    assert silo.requests[-1].status == 401


async def test_build_hub_passes_a_rate_limit_on(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str
) -> None:
    """The caller learns how long to wait instead of getting a hub that can do less."""
    silo.rate_limit("/admin/users", retry_after=12)

    with pytest.raises(SiloRateLimitError) as raised:
        await build_hub(http, silo.url, [admin_key])

    assert raised.value.retry_after == 12


async def test_a_hub_whose_key_is_good_for_nothing_has_no_capabilities(
    silo: FakeSilo, http: aiohttp.ClientSession, viewer: dict[str, Any]
) -> None:
    """Such a key is not an error of the hub; every capability is simply missing."""
    key = silo.add_key(user=viewer, scopes=("libraries:read",))

    hub = await build_hub(http, silo.url, [key])

    assert hub.capabilities == frozenset()
    assert not any(hub.has(capability) for capability in Capability)
    assert (hub.profile_id, hub.profiles) == (None, [])
    assert (hub.control_actions, hub.session_features) == ((), {})
    for capability in Capability:
        with pytest.raises(SiloCapabilityError) as raised:
            hub.client(capability)
        assert raised.value.capability is capability
        with pytest.raises(SiloCapabilityError):
            hub.access(capability)
    assert hub.any_client.url == silo.url


def test_a_capability_error_names_what_is_missing() -> None:
    """The message is fit for a log line and the capability for code."""
    error = SiloCapabilityError(Capability.STATS)

    assert str(error) == "No configured API key provides the 'stats' capability"
    assert error.capability is Capability.STATS
    assert isinstance(error, SiloError)


async def test_describe_summarizes_the_hub_and_holds_no_secret(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str, monitor_key: str
) -> None:
    """The description is plain data for diagnostics: no key, no profile names."""
    hub = await build_hub(http, silo.url, [admin_key, monitor_key])

    description = hub.describe()

    assert description == {
        "url": silo.url,
        "server_version": "1.0.0-fake",
        "server_id": "silo-fake-7d1c2b",
        "keys": [
            {
                "capabilities": names(ADMIN_CAPABILITIES),
                "control_actions": list(ACTIONS),
                "role": "admin",
                "profiles": 1,
            },
            {
                "capabilities": names(MONITOR_CAPABILITIES),
                "control_actions": list(ACTIONS),
                "role": None,
                "profiles": 0,
            },
        ],
    }
    text = json.dumps(description)
    assert admin_key not in text
    assert monitor_key not in text
    assert "sa_" not in text
    assert "Marta" not in text


async def test_build_hub_gives_every_client_the_user_agent_and_the_preferred_profile(
    silo: FakeSilo, http: aiohttp.ClientSession, family: dict[str, Any]
) -> None:
    """The options reach the clients and the probe."""
    silo.add_profile("Main", user=family)
    guest = silo.add_profile("Guest", user=family)
    key = silo.add_key(user=family)

    hub = await build_hub(
        http,
        silo.url,
        [key],
        preferred_profile=guest["id"],
        user_agent="SiloHA (Home Assistant)",
    )

    assert hub.profile_id == guest["id"]
    assert {sent.headers["User-Agent"] for sent in silo.requests} == {"SiloHA (Home Assistant)"}
