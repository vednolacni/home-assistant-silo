"""Tests of the capability probe and of the hub that routes calls to keys."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from fnmatch import fnmatchcase
import json
from typing import Any, cast
import uuid

import aiohttp
import pytest

from custom_components.ha_silo import api, hub as hub_module
from custom_components.ha_silo.api import (
    SiloApiError,
    SiloAuthError,
    SiloClient,
    SiloConnectionError,
    SiloError,
    SiloPermissionError,
    SiloRateLimitError,
    SiloRedirectError,
    SiloResponseError,
    SiloTimeoutError,
    SiloUnavailableError,
)
from custom_components.ha_silo.hub import (
    MAX_PROFILE_PROBES,
    Capability,
    KeyAccess,
    SiloCapabilityError,
    SiloHub,
    SiloUnsupportedError,
    build_hub,
    find_profile,
    probe_key,
    profile_names,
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
    Capability.ISSUES,
    Capability.INSIGHTS,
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


async def test_the_probe_changes_nothing_and_mints_one_ticket(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    """Every request of a probe, in order. The unused ticket just expires."""
    playing = silo.add_session()["session_id"]

    await probe_key(monitor_client)

    # The one command names no live session and lacks both members a command needs.
    (command,) = silo.requests_to("/admin/sessions/*/pause")
    session_id = command.path.split("/")[3]
    assert str(uuid.UUID(session_id)) == session_id != playing
    assert (command.body, command.status) == ({}, 422)
    assert silo.commands == []
    # The one decision is about a request that cannot exist.
    (decision,) = silo.requests_to("/admin/requests/*/approve")
    request_id = decision.path.split("/")[3]
    assert str(uuid.UUID(request_id)) == request_id
    assert decision.body == {}
    (people,) = silo.requests_to("/admin/insights/people")

    assert [(sent.method, sent.path, sent.query) for sent in silo.requests] == [
        ("GET", "/admin/sessions/capabilities", {}),
        ("GET", "/admin/sessions", {"limit": "1"}),
        ("GET", "/admin/sessions/command-capabilities", {}),
        ("POST", command.path, {}),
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
        ("GET", "/admin/issues/counts", {}),
        ("GET", "/admin/backups", {}),
        ("GET", "/scan/capabilities", {}),
        ("POST", decision.path, {}),
        ("GET", "/admin/insights/capabilities", {}),
        ("GET", "/admin/insights/people", people.query),
    ]
    assert (people.query["limit"], people.query["range"]) == ("1", "custom")
    assert people.query["from_date"] == people.query["to_date"]
    assert all(sent.text == "" for sent in silo.requests if sent not in (command, decision))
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

    assert access.capabilities == MONITOR_CAPABILITIES | {Capability.CATALOG, Capability.WATCH}
    assert access.account["role"] == "admin"
    assert access.profile_id == owner_profile


async def test_an_unscoped_key_of_an_ordinary_account_only_acts_for_its_profiles(
    silo: FakeSilo, make_client: Callable[..., SiloClient], viewer: dict[str, Any]
) -> None:
    """Without the administrator role there is nothing to monitor, and no scope opens the socket."""
    access = await probe_key(make_client(silo.add_key(user=viewer)))

    assert access.capabilities == {Capability.CATALOG, Capability.WATCH, Capability.CALENDAR}


async def test_a_key_scoped_to_libraries_is_good_for_nothing(
    silo: FakeSilo, make_client: Callable[..., SiloClient], viewer: dict[str, Any]
) -> None:
    """A valid key that may do none of the things the integration needs."""
    access = await probe_key(make_client(silo.add_key(user=viewer, scopes=("libraries:read",))))

    assert access == KeyAccess()
    assert catalog_probes(silo) == []
    assert all(sent.status in (200, 403) for sent in silo.requests)


async def test_a_key_that_reads_the_account_but_not_the_catalog_cannot_browse(
    silo: FakeSilo,
    make_client: Callable[..., SiloClient],
    viewer: dict[str, Any],
    viewer_profile: str,
) -> None:
    """Knowing the profiles is not enough: the catalog must answer for one of them."""
    access = await probe_key(make_client(silo.add_key(user=viewer, scopes=("watch:write",))))

    # It may set watched and favorite, which helps beside a key that browses.
    assert access.capabilities == {Capability.WATCH}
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


async def test_a_key_that_only_watches_has_no_control(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str
) -> None:
    """The command document answers it with ``allowed: true``; only a command tells."""
    watching = silo.add_key(scopes=(MONITOR,))

    hub = await build_hub(http, silo.url, [watching])

    assert hub.capabilities == MONITOR_CAPABILITIES - {Capability.CONTROL}
    assert hub.control_actions == ()

    # Beside a key that may command, each does its part.
    both = await build_hub(http, silo.url, [watching, admin_key])
    await both.client(Capability.SESSIONS).sessions()
    assert silo.requests[-1].bearer == watching
    session_id = silo.add_session()["session_id"]
    await both.client(Capability.CONTROL).session_command(session_id, "pause")
    assert (silo.requests[-1].bearer, silo.requests[-1].status) == (admin_key, 202)


@pytest.mark.parametrize(
    ("status", "granted"),
    [(400, True), (404, True), (409, True), (422, True), (403, False), (405, False), (501, False)],
)
async def test_the_answer_to_an_empty_command_tells_who_may_send_one(
    silo: FakeSilo, monitor_client: SiloClient, status: int, granted: bool
) -> None:
    """Whatever the server finds wrong with the command, it admitted the key first."""
    silo.fail("/admin/sessions/*/pause", status)

    access = await probe_key(monitor_client)

    assert (Capability.CONTROL in access.capabilities) is granted
    assert access.control_actions == (ACTIONS if granted else ())


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, SiloAuthError), (429, SiloRateLimitError), (503, SiloUnavailableError)],
)
async def test_an_empty_command_that_settles_nothing_ends_the_probe(
    silo: FakeSilo, monitor_client: SiloClient, status: int, error: type[SiloApiError]
) -> None:
    """These answers do not say whether the key may command."""
    silo.fail("/admin/sessions/*/pause", status)

    with pytest.raises(error):
        await probe_key(monitor_client)


async def test_a_key_that_reads_session_summaries_only_does_not_watch(
    silo: FakeSilo, http: aiohttp.ClientSession, monitor_key: str
) -> None:
    """The narrow scope reads the capability document but not the sessions."""
    narrow = silo.add_key(scopes=("admin:sessions:summary:read", "catalog:read"))

    hub = await build_hub(http, silo.url, [narrow, monitor_key])

    assert hub.access(Capability.CATALOG).capabilities == USER_CAPABILITIES
    await hub.client(Capability.SESSIONS).sessions()
    assert (silo.requests[-1].bearer, silo.requests[-1].status) == (monitor_key, 200)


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
        ("insights_features", Capability.INSIGHTS),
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


async def test_a_pin_does_not_change_the_order_of_the_profiles(
    silo: FakeSilo, make_client: Callable[..., SiloClient], family: dict[str, Any]
) -> None:
    """A key skips every PIN, so a locked primary profile is still the default."""
    silo.add_profile("Kids", user=family, is_primary=False)
    parents = silo.add_profile("Parents", user=family, has_pin=True, is_primary=True)

    access = await probe_key(make_client(silo.add_key(user=family)))

    assert access.profile_id == parents["id"]
    assert catalog_probes(silo) == [parents["id"]]


async def test_a_locked_profile_is_used_where_the_key_may_act_as_it(
    silo: FakeSilo, make_client: Callable[..., SiloClient], family: dict[str, Any]
) -> None:
    """The contract lets an account key act as a PIN-protected profile without proof."""
    parents = silo.add_profile("Parents", user=family, has_pin=True)

    access = await probe_key(make_client(silo.add_key(user=family)))

    assert Capability.CATALOG in access.capabilities
    assert access.profile_id == parents["id"]
    assert usable_profiles(access.profiles) == [parents]


async def test_a_key_bound_to_a_profile_uses_that_profile_only(
    silo: FakeSilo, make_client: Callable[..., SiloClient], family: dict[str, Any]
) -> None:
    """The server lists such a key its own profile, whatever was preferred before."""
    parents = silo.add_profile("Parents", user=family)
    kids = silo.add_profile("Kids", user=family, has_pin=True)
    key = silo.add_key(user=family, scopes=("catalog:read",), profile=kids)

    access = await probe_key(make_client(key), preferred_profile=parents["id"])

    assert access.profile_id == kids["id"]
    assert usable_profiles(access.profiles) == [kids]
    assert catalog_probes(silo) == [kids["id"]]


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


def test_usable_profiles_leaves_out_rows_without_an_id() -> None:
    """The profiles offered for selection: a PIN does not keep a key out."""
    opened = {"id": "p-1", "name": "Kids", "has_pin": False}
    locked = {"id": "p-2", "name": "Parents", "has_pin": True}
    unmarked = {"id": "p-3", "name": "Guest"}
    profiles = [opened, locked, {"name": "Ghost"}, {"id": ""}, unmarked]

    assert usable_profiles(profiles) == [opened, locked, unmarked]
    assert usable_profiles([]) == []


@pytest.mark.parametrize(
    ("wanted", "found"),
    [
        ("p-1", "p-1"),
        ("Kids", "p-1"),
        ("KIDS", "p-1"),
        ("Guest", "p-3"),
        # Spelled exactly like that goes before the one that comes first.
        ("guest", "p-4"),
        # An id goes before a name.
        ("p-2", "p-2"),
        ("Parents", None),
        ("", None),
    ],
)
def test_a_profile_is_named_by_its_id_or_its_name(wanted: str, found: str | None) -> None:
    """The actions and the library card take either."""
    profiles = [
        {"id": "p-1", "name": " Kids "},
        {"id": "p-3", "name": "Guest"},
        {"id": "p-4", "name": "guest"},
        {"id": "p-5", "name": "p-2"},
        {"id": "p-2", "name": "Anton"},
        {"name": "Parents"},
    ]
    assert find_profile(profiles, wanted) == found


def test_the_names_of_the_profiles() -> None:
    """One without a name is a profile, too."""
    profiles = [{"id": "p-1", "name": " Kids "}, {"id": "p-2", "name": None}, {"name": "Ghost"}]
    assert profile_names(profiles) == {"p-1": "Kids", "p-2": ""}
    assert find_profile(profiles, "p-2") == "p-2"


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


#: Reads a hub can do without, with the capability each one decides.
OPTIONAL_READS = [
    ("/admin/users", Capability.DIRECTORY),
    ("/admin/system/resources", Capability.RESOURCES),
    ("/admin/server/status", Capability.STATUS),
    ("/admin/requests/counts", Capability.REQUESTS),
    ("/admin/stats", Capability.STATS),
    ("/libraries", Capability.LIBRARIES),
    ("/admin/issues/counts", Capability.ISSUES),
    ("/admin/backups", Capability.BACKUPS),
    ("/admin/insights/people", Capability.INSIGHTS),
    ("/calendar", Capability.CALENDAR),
]
#: Reads that decide what the integration sets up.
CORE_READS = [
    "/admin/sessions/capabilities",
    "/admin/sessions",
    "/admin/sessions/command-capabilities",
    "/admin/sessions/*/pause",
    "/events/capabilities",
    "/account/me",
    "/profiles",
    "/catalog",
    "/scan/capabilities",
]


#: What is tried, with the capability each one decides.
OPTIONAL_TRIES = [
    ("/admin/requests/*/approve", Capability.REQUEST_DECISIONS),
    ("/favorites/*", Capability.WATCH),
]


@pytest.mark.parametrize("status", [400, 403, 404, 409, 422, 501])
@pytest.mark.parametrize(("path", "capability"), OPTIONAL_READS)
async def test_a_refusal_costs_only_the_capability_that_was_asked_for(
    silo: FakeSilo, admin_client: SiloClient, path: str, capability: Capability, status: int
) -> None:
    """A missing permission and a missing operation both mean "not available"."""
    silo.fail(path, status)

    access = await probe_key(admin_client)

    lost = {capability}
    if capability is Capability.REQUESTS:
        lost.add(Capability.REQUEST_DECISIONS)  # nothing to decide without them
    assert access.capabilities == ADMIN_CAPABILITIES - lost


async def test_a_server_without_requests_has_none_to_decide(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    """Its "not found" for the decision looks like that for a request nobody made."""
    silo.fail("/admin/requests/*", 404)

    access = await probe_key(admin_client)

    lost = {Capability.REQUESTS, Capability.REQUEST_DECISIONS}
    assert access.capabilities == ADMIN_CAPABILITIES - lost
    assert silo.requests_to("/admin/requests/*/approve") == []


@pytest.mark.parametrize("status", [408, 500, 502, 503, 504])
@pytest.mark.parametrize(("path", "capability"), OPTIONAL_READS + OPTIONAL_TRIES)
async def test_a_service_that_is_down_keeps_its_capability(
    silo: FakeSilo, admin_client: SiloClient, path: str, capability: Capability, status: int
) -> None:
    """Scope and role are checked before the operation runs, so the key was admitted."""
    silo.fail(path, status)

    access = await probe_key(admin_client)

    assert access.capabilities == ADMIN_CAPABILITIES
    assert access.assumed == {capability}


#: What is asked for things a hub can do without, documents and tries included.
OPTIONAL_PROBES = [
    *(path for path, _ in OPTIONAL_READS),
    "/admin/insights/capabilities",
    "/admin/requests/*/approve",
    "/favorites/*",
]


def hang(silo: FakeSilo, client: SiloClient, monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    """Leave the requests to a path unanswered, and do not wait long for them."""
    request = client.request

    async def impatient(method: str, asked: str, **options: Any) -> Any:
        limit = 0.05 if fnmatchcase(asked, path) else api.DEFAULT_TIMEOUT
        return await request(method, asked, request_timeout=limit, **options)

    monkeypatch.setattr(client, "request", impatient)
    silo.stall(path)


@pytest.mark.parametrize("path", OPTIONAL_PROBES)
async def test_a_service_that_hangs_keeps_its_capability(
    silo: FakeSilo, admin_client: SiloClient, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """One answer that does not come is no reason to do without all the others."""
    hang(silo, admin_client, monkeypatch, path)

    access = await probe_key(admin_client)

    assert access.capabilities == ADMIN_CAPABILITIES
    # The statistics answered, whatever their document did.
    assert len(access.assumed) == (path != "/admin/insights/capabilities")
    assert silo.requests_to(path)


async def test_a_probe_without_a_fault_assumes_nothing(
    admin_client: SiloClient, monitor_client: SiloClient
) -> None:
    for client in (admin_client, monitor_client):
        assert (await probe_key(client)).assumed == set()


@pytest.mark.parametrize("status", [408, 500, 503])
async def test_statistics_that_are_down_keep_their_capability(
    silo: FakeSilo, admin_client: SiloClient, status: int
) -> None:
    """The document and what it describes fail together."""
    silo.fail("/admin/insights/*", status)

    assert (await probe_key(admin_client)).capabilities == ADMIN_CAPABILITIES


async def test_statistics_whose_document_is_down_still_check_the_key(
    silo: FakeSilo, admin_client: SiloClient
) -> None:
    silo.fail("/admin/insights/capabilities", 503)
    silo.fail("/admin/insights/people", 403)

    access = await probe_key(admin_client)

    assert access.capabilities == ADMIN_CAPABILITIES - {Capability.INSIGHTS}


@pytest.mark.parametrize("status", [500, 503])
async def test_a_ticket_that_cannot_be_minted_right_now_keeps_events(
    silo: FakeSilo, monitor_client: SiloClient, status: int
) -> None:
    """The document allowed the key, and the socket loop tries again by itself."""
    silo.fail("/events/ws-ticket", status)

    access = await probe_key(monitor_client)

    assert access.capabilities == MONITOR_CAPABILITIES
    assert access.assumed == {Capability.EVENTS}


async def test_a_ticket_that_does_not_come_keeps_events(
    silo: FakeSilo, monitor_client: SiloClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    hang(silo, monitor_client, monkeypatch, "/events/ws-ticket")

    access = await probe_key(monitor_client)

    assert access.capabilities == MONITOR_CAPABILITIES
    assert access.assumed == {Capability.EVENTS}


@pytest.mark.parametrize("status", [408, 500, 503])
@pytest.mark.parametrize("path", CORE_READS)
async def test_a_server_failure_in_a_core_read_ends_the_probe(
    silo: FakeSilo, make_client: Callable[..., SiloClient], path: str, status: int
) -> None:
    """It decides nothing about the key, so the caller has to come back later."""
    silo.add_profile("Second")
    # The events document answers an unscoped key too, so one key meets them all.
    silo.fail(path, status)

    with pytest.raises(SiloUnavailableError) as raised:
        await probe_key(make_client(silo.add_key()))

    assert raised.value.status == status
    # No second profile is tried behind a failing one.
    assert len(silo.requests_to(path)) == 1


@pytest.mark.parametrize(
    ("path", "capability"),
    [
        ("/admin/sessions/capabilities", Capability.SESSIONS),
        ("/admin/sessions", Capability.SESSIONS),
        ("/admin/sessions/command-capabilities", Capability.CONTROL),
        ("/catalog", Capability.CATALOG),
        ("/scan/capabilities", Capability.SCAN),
    ],
)
@pytest.mark.parametrize("status", [403, 409, 501])
async def test_a_refused_core_read_costs_its_capability(
    silo: FakeSilo, admin_client: SiloClient, path: str, capability: Capability, status: int
) -> None:
    """An answer about the key or the server build is believed."""
    silo.fail(path, status)
    lost = {capability}
    if capability is Capability.CATALOG:
        lost.add(Capability.CALENDAR)  # needs the profile that browses

    assert (await probe_key(admin_client)).capabilities == ADMIN_CAPABILITIES - lost


@pytest.mark.parametrize("path", ["/admin/server/status", "/admin/insights/capabilities"])
async def test_a_connection_that_fails_ends_the_probe(
    silo: FakeSilo, admin_client: SiloClient, path: str
) -> None:
    """A server that went away says nothing about the key."""
    silo.drop(path)

    with pytest.raises(SiloConnectionError):
        await probe_key(admin_client)

    assert silo.requests[-1].path == path


async def test_a_core_read_that_hangs_ends_the_probe(
    silo: FakeSilo, admin_client: SiloClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    hang(silo, admin_client, monkeypatch, "/profiles")

    with pytest.raises(SiloTimeoutError):
        await probe_key(admin_client)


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

    item = silo.add_item("Northern Lights")["content_id"]
    wish = silo.add_request("Paper Harbor")["id"]
    day = date(2026, 12, 20)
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
        Capability.WATCH: lambda client: client.set_favorite(hub.profile_id or "", item, True),
        Capability.DIRECTORY: lambda client: client.admin_devices(),
        Capability.RESOURCES: lambda client: client.system_resources(),
        Capability.STATUS: lambda client: client.server_status(),
        Capability.REQUESTS: lambda client: client.request_counts(),
        Capability.STATS: lambda client: client.admin_stats(),
        Capability.LIBRARIES: lambda client: client.libraries(),
        Capability.SCAN: lambda client: client.scan_capabilities(),
        Capability.ISSUES: lambda client: client.issue_counts(),
        Capability.BACKUPS: lambda client: client.backups(),
        Capability.REQUEST_DECISIONS: lambda client: client.decide_request(wish, "approve"),
        Capability.INSIGHTS: lambda client: client.people_insights(day, "UTC", limit=1),
        Capability.CALENDAR: lambda client: client.release_calendar(
            hub.profile_id or "", day, day, "UTC"
        ),
    }
    used: dict[Capability, str | None] = {}
    for capability, call in calls.items():
        await call(hub.client(capability))
        assert silo.requests[-1].status in (200, 204), capability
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


@pytest.mark.parametrize(
    ("path", "capability"),
    [("/admin/backups", Capability.BACKUPS), ("/admin/stats", Capability.STATS)],
)
async def test_a_key_that_proved_a_capability_goes_before_one_that_did_not(
    silo: FakeSilo,
    http: aiohttp.ClientSession,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    capability: Capability,
) -> None:
    """One stall of a scoped key must not send the administrator's work to it."""
    scoped = SiloClient(http, silo.url, silo.add_key(scopes=MONITOR_SCOPES))
    admin = SiloClient(http, silo.url, silo.add_key())
    hang(silo, scoped, monkeypatch, path)
    first = await probe_key(scoped)
    silo.clear_faults()
    second = await probe_key(admin)
    assert first.assumed == {capability}

    both = SiloHub([scoped, admin], [first, second], info={}, server_id=None)
    assert both.client(capability) is admin
    assert both.client(Capability.SESSIONS) is scoped

    alone = SiloHub([scoped], [first], info={}, server_id=None)
    assert alone.client(capability) is scoped


def test_events_that_are_only_assumed_still_want_sessions_beside_them() -> None:
    """A key without sessions opens the socket, but hears nothing about them."""
    clients = [
        SiloClient(cast(aiohttp.ClientSession, None), "http://silo.test", f"sa_fake_{number}")
        for number in range(3)
    ]
    both = {Capability.EVENTS, Capability.SESSIONS}
    access = [
        KeyAccess({Capability.EVENTS}),
        KeyAccess(set(both), assumed={Capability.EVENTS}),
        KeyAccess(set(both)),
    ]

    def events(count: int) -> SiloClient:
        hub = SiloHub(clients[:count], access[:count], info={}, server_id=None)
        return hub.client(Capability.EVENTS)

    assert events(2) is clients[1]
    assert events(3) is clients[2]


async def test_a_write_goes_to_the_key_that_proved_that_it_may(
    silo: FakeSilo,
    http: aiohttp.ClientSession,
    viewer: dict[str, Any],
    viewer_profile: str,
) -> None:
    """The browsing key writes only while no other key of the account is sure to."""
    reader = silo.add_key(user=viewer, scopes=("catalog:read",))
    writer = silo.add_key(user=viewer, scopes=("watch:write",))
    silo.fail("/favorites/*", 503, times=1)
    hub = await build_hub(http, silo.url, [reader, writer])

    await hub.set_favorite(viewer_profile, silo.add_item("Northern Lights")["content_id"], True)
    assert silo.requests[-1].bearer == writer

    silo.fail("/favorites/*", 503, times=1)
    alone = await build_hub(http, silo.url, [reader])
    assert alone.can_write_state_for(viewer_profile)


@pytest.mark.parametrize(
    ("library", "calendar", "expected"),
    [("1", "1", False), ("1", "2", True), ("1", None, True), (None, None, True)],
)
def test_the_account_of_the_calendars(
    library: str | None, calendar: str | None, expected: bool
) -> None:
    """An account that is not known is taken for another one."""
    browses, plans = {Capability.CATALOG}, {Capability.CATALOG, Capability.CALENDAR}
    clients = [
        SiloClient(cast(aiohttp.ClientSession, None), "http://silo.test", f"sa_fake_{number}")
        for number in range(2)
    ]

    def hub(*rows: tuple[set[Capability], str | None]) -> SiloHub:
        access = [KeyAccess(set(found), account={"id": account}) for found, account in rows]
        return SiloHub(clients[: len(rows)], access, info={}, server_id=None)

    assert hub((browses, library), (plans, calendar)).calendar_is_elsewhere is expected
    # One key for both, and no calendar at all.
    assert not hub((plans, library), (plans, calendar)).calendar_is_elsewhere
    assert not hub((browses, library), (browses, calendar)).calendar_is_elsewhere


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


@pytest.mark.parametrize("status", [401, 403, 404, 501])
async def test_an_address_that_refuses_the_server_document_is_not_a_silo_server(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str, status: int
) -> None:
    """The document needs no key, so a Silo server does not refuse it."""
    silo.fail("/system/info", status)

    with pytest.raises(SiloUnsupportedError) as raised:
        await build_hub(http, silo.url, [admin_key])

    cause = raised.value.__cause__
    assert isinstance(cause, SiloApiError)
    assert cause.status == status
    assert str(raised.value) == f"The address did not answer like a Silo server ({cause})"
    assert len(silo.requests) == 1


@pytest.mark.parametrize("path", ["/system/info", "/system/identity"])
@pytest.mark.parametrize(
    ("status", "error"),
    [
        (408, SiloUnavailableError),
        (429, SiloRateLimitError),
        (500, SiloUnavailableError),
        (503, SiloUnavailableError),
    ],
)
async def test_a_server_that_is_starting_or_overloaded_is_not_judged(
    silo: FakeSilo,
    http: aiohttp.ClientSession,
    admin_key: str,
    path: str,
    status: int,
    error: type[SiloApiError],
) -> None:
    """Neither "not Silo" nor a server without an id: the caller tries again later."""
    silo.fail(path, status)

    with pytest.raises(error):
        await build_hub(http, silo.url, [admin_key])

    assert all(sent.bearer is None for sent in silo.requests)


class TlsSession:
    """Reach the fake over https addresses, which it cannot serve itself.

    Stands in for ``ClientSession.request``: an https address is asked for over
    plain http, and both forms are noted.
    """

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Wrap a real session."""
        self._session = session
        self.urls: list[str] = []

    def request(self, method: str, url: str, **options: Any) -> Any:
        """Note the address and make the call."""
        self.urls.append(url)
        return self._session.request(method, url.replace("https://", "http://", 1), **options)


@pytest.mark.parametrize("base_path", ["", "/silo"])
async def test_a_redirect_to_https_on_the_same_host_is_adopted(
    http: aiohttp.ClientSession, base_path: str
) -> None:
    """The keys go to the https address, and the first address never sees one."""
    async with FakeSilo(base_path=base_path) as plain, FakeSilo(base_path=base_path) as secure:
        key = secure.add_key()
        address = secure.url.replace("http://", "https://", 1)
        plain.redirect_to = address
        session = TlsSession(http)

        hub = await build_hub(cast(aiohttp.ClientSession, session), plain.url, [key])

        assert hub.url == address
        assert hub.capabilities == ADMIN_CAPABILITIES
        assert [(sent.path, sent.bearer) for sent in plain.requests] == [("/system/info", None)]
        assert all(url.startswith("https://") for url in session.urls[1:])
        assert (secure.requests[0].path, secure.requests[0].bearer) == ("/system/info", None)


async def test_a_second_redirect_is_not_adopted(http: aiohttp.ClientSession) -> None:
    """One step is a proxy that wants https; a chain is something else."""
    async with FakeSilo() as silo:
        silo.redirect_to = silo.url.replace("http://", "https://", 1)
        session = cast(aiohttp.ClientSession, TlsSession(http))

        with pytest.raises(SiloRedirectError):
            await build_hub(session, silo.url, [silo.add_key()])

        assert [sent.bearer for sent in silo.requests] == [None, None]


@pytest.mark.parametrize(
    "location",
    [
        # Another host, plain http, another path, a login page, nothing at all.
        "https://silo.test/api/v2/system/info",
        "http://127.0.0.1:1/api/v2/system/info",
        "https://127.0.0.1/silo/api/v2/system/info",
        "https://127.0.0.1/login?next=/api/v2/system/info",
        "https://127.0.0.1/api/v2/system/info?ticket=1",
        "",
    ],
)
async def test_any_other_redirect_is_passed_on_before_a_key_is_sent(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str, location: str
) -> None:
    """The user has to say where the server really is."""
    silo.respond("/system/info", status=302, headers={"Location": location})

    with pytest.raises(SiloRedirectError) as raised:
        await build_hub(http, silo.url, [admin_key])

    assert (raised.value.location or "") == location
    assert [(sent.path, sent.bearer) for sent in silo.requests] == [("/system/info", None)]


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


@pytest.mark.parametrize("status", [403, 404, 501])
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


@pytest.mark.parametrize(
    ("version", "expected"), [("", None), (None, None), ("unavailable", None), (7, "7")]
)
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


async def test_refresh_info_tells_whether_the_version_changed(
    silo: FakeSilo, http: aiohttp.ClientSession, monitor_key: str
) -> None:
    """The version read at setup goes stale when the server is updated."""
    hub = await build_hub(http, silo.url, [monitor_key])

    assert await hub.refresh_info() is False
    silo.system_info["server_version"] = "1.1.0-fake"
    assert await hub.refresh_info() is True
    assert hub.server_version == "1.1.0-fake"
    silo.system_info["server_version"] = "unavailable"
    assert await hub.refresh_info() is True
    assert hub.server_version is None
    silo.system_info["contract_digest"] = "sha256:other"
    assert await hub.refresh_info() is False
    assert hub.info["contract_digest"] == "sha256:other"
    assert silo.requests[-1].bearer is None


async def test_refresh_info_keeps_what_it_knew_when_the_read_fails(
    silo: FakeSilo, http: aiohttp.ClientSession, monitor_key: str
) -> None:
    """An outage, or something else answering in between, changes nothing."""
    hub = await build_hub(http, silo.url, [monitor_key])

    silo.fail("/system/info", 503, times=1)
    with pytest.raises(SiloUnavailableError):
        await hub.refresh_info()
    silo.respond("/system/info", {"message": "updating"})
    with pytest.raises(SiloResponseError):
        await hub.refresh_info()

    assert (hub.info, hub.server_version) == (silo.system_info, "1.0.0-fake")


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


async def test_two_setups_in_a_row_fit_into_the_budget_of_a_key(
    silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str, naps: list[float]
) -> None:
    """The config flow and the setup right after it, then a directory of thirty accounts."""
    for number in range(30):
        silo.add_user(f"user{number}", profiles=("Main",))
    silo.key_budget = 20
    silo.clock = lambda: sum(naps)

    await build_hub(http, silo.url, [admin_key])
    hub = await build_hub(http, silo.url, [admin_key])
    client = hub.client(Capability.DIRECTORY)
    for user in await client.admin_users():
        await client.admin_user_profiles(user["id"])

    assert hub.capabilities == ADMIN_CAPABILITIES
    assert 0 < sum(naps) <= 5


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
        user_agent="ha-silo (Home Assistant)",
    )

    assert hub.profile_id == guest["id"]
    assert {sent.headers["User-Agent"] for sent in silo.requests} == {"ha-silo (Home Assistant)"}


async def test_a_written_state_reaches_the_server_and_the_listeners(
    silo: FakeSilo, admin_client: SiloClient, owner_profile: str
) -> None:
    """Whoever shows watched and favorite hears of a change at once."""
    hub = SiloHub([admin_client], [await probe_key(admin_client)], info={}, server_id=None)
    item = silo.add_item("Northern Lights")["content_id"]
    heard: list[tuple[str, str]] = []
    remove = hub.add_state_listener(lambda profile, content: heard.append((profile, content)))

    assert hub.can_write_state
    await hub.set_watched(owner_profile, item, True)
    await hub.set_favorite(owner_profile, item, True)

    who = (silo.owner["id"], owner_profile, item)
    assert who in silo.watched
    assert who in silo.favorites
    assert heard == [(owner_profile, item), (owner_profile, item)]

    remove()
    remove()
    await hub.set_watched(owner_profile, item, False)

    assert who not in silo.watched
    assert len(heard) == 2


@pytest.mark.parametrize(
    ("scopes", "may_write"),
    [
        (("catalog:read",), False),
        (("catalog:read", "watch:read"), False),
        (("catalog:read", "watch:write"), True),
        ((), True),
    ],
)
async def test_the_probe_finds_out_whether_a_key_may_write_state(
    silo: FakeSilo,
    make_client: Callable[..., SiloClient],
    viewer: dict[str, Any],
    viewer_profile: str,
    scopes: tuple[str, ...],
    may_write: bool,
) -> None:
    """One request that changes nothing tells, because a key cannot read its scopes."""
    access = await probe_key(make_client(silo.add_key(user=viewer, scopes=scopes)))

    assert (Capability.WATCH in access.capabilities) is may_write
    (tried,) = [sent for sent in silo.requests if sent.path.startswith("/favorites/")]
    assert (tried.method, tried.profile_id) == ("DELETE", viewer_profile)
    assert str(uuid.UUID(tried.path.rpartition("/")[2])) in tried.path
    assert (silo.favorites, silo.watched) == (set(), set())


@pytest.mark.parametrize(
    ("status", "may_write"), [(400, True), (404, True), (501, False), (500, True), (503, True)]
)
async def test_the_write_probe_reads_what_a_refusal_means(
    silo: FakeSilo, admin_client: SiloClient, status: int, may_write: bool
) -> None:
    """The scope is checked before the item is looked up, and before anything can break."""
    silo.fail("/favorites/*", status)

    access = await probe_key(admin_client)

    assert (Capability.WATCH in access.capabilities) is may_write
    assert Capability.CATALOG in access.capabilities


@pytest.mark.parametrize("reader_first", [True, False])
async def test_a_write_goes_to_the_key_of_the_account_that_may_write(
    silo: FakeSilo,
    http: aiohttp.ClientSession,
    viewer: dict[str, Any],
    viewer_profile: str,
    reader_first: bool,
) -> None:
    """A key that only reads browses, and the other key of the account sets the state."""
    reader = silo.add_key(user=viewer, scopes=("catalog:read",))
    writer = silo.add_key(user=viewer, scopes=("watch:write",))
    hub = await build_hub(http, silo.url, [reader, writer] if reader_first else [writer, reader])
    item = silo.add_item("Northern Lights")["content_id"]
    heard: list[tuple[str, str]] = []
    hub.add_state_listener(lambda profile, content: heard.append((profile, content)))
    before = len(silo.requests)

    assert hub.can_write_state
    await hub.set_watched(viewer_profile, item, True)
    await hub.set_favorite(viewer_profile, item, True)

    assert [sent.bearer for sent in silo.requests[before:]] == [writer, writer]
    assert (viewer["id"], viewer_profile, item) in silo.watched
    assert (viewer["id"], viewer_profile, item) in silo.favorites
    assert heard == [(viewer_profile, item)] * 2


async def test_a_write_never_goes_to_a_key_of_another_account(
    silo: FakeSilo,
    http: aiohttp.ClientSession,
    user_key: str,
    admin_key: str,
    viewer_profile: str,
) -> None:
    """The administrator's key may write, but for the administrator only."""
    hub = await build_hub(http, silo.url, [user_key, admin_key])
    item = silo.add_item("Northern Lights")["content_id"]
    heard: list[str] = []
    hub.add_state_listener(lambda profile, content: heard.append(content))
    before = len(silo.requests)

    assert hub.has(Capability.WATCH)
    assert not hub.can_write_state
    with pytest.raises(SiloPermissionError):
        await hub.set_watched(viewer_profile, item, True)

    assert [sent.bearer for sent in silo.requests[before:]] == [user_key]
    assert (silo.watched, heard) == (set(), [])


async def test_writing_is_told_for_each_profile(
    silo: FakeSilo, http: aiohttp.ClientSession, viewer: dict[str, Any], viewer_profile: str
) -> None:
    """A second key bound to one profile writes for that one, not for its neighbor."""
    other = silo.add_profile("Second viewer", user=viewer)
    reader = silo.add_key(user=viewer, scopes=("catalog:read",))
    writer = silo.add_key(user=viewer, scopes=("catalog:read", "watch:write"), profile=other)
    hub = await build_hub(http, silo.url, [reader, writer])

    assert hub.can_write_state
    assert hub.can_write_state_for(other["id"])
    assert not hub.can_write_state_for(viewer_profile)
    assert not hub.can_write_state_for("nobody")


def test_a_key_bound_to_another_profile_does_not_write() -> None:
    """Same account, but the server shows the key a different profile only."""
    reader, writer = (
        SiloClient(cast(aiohttp.ClientSession, None), "http://silo.test", f"sa_fake_{number}")
        for number in range(2)
    )
    browsing = KeyAccess(
        capabilities={Capability.CATALOG},
        account={"id": 7},
        profiles=[{"id": "p-1"}],
        profile_id="p-1",
    )

    def can_write(profile: str, account: dict[str, Any]) -> bool:
        writing = KeyAccess(
            capabilities={Capability.WATCH}, account=account, profiles=[{"id": profile}]
        )
        hub = SiloHub([reader, writer], [browsing, writing], info={}, server_id=None)
        return hub.can_write_state

    assert can_write("p-1", {"id": 7})
    assert not can_write("p-2", {"id": 7})
    # An account that could not be read proves nothing.
    assert not can_write("p-1", {})


async def test_a_refused_write_is_not_announced(
    silo: FakeSilo, admin_client: SiloClient, owner_profile: str
) -> None:
    """Listeners read the server again, so they are told of real changes only."""
    hub = SiloHub([admin_client], [await probe_key(admin_client)], info={}, server_id=None)
    heard: list[tuple[str, str]] = []
    hub.add_state_listener(lambda profile, content: heard.append((profile, content)))

    with pytest.raises(SiloError):
        await hub.set_favorite(owner_profile, "movie-that-is-gone", True)

    assert heard == []


async def test_a_failing_listener_does_not_undo_the_write(
    silo: FakeSilo, admin_client: SiloClient, owner_profile: str
) -> None:
    """One broken listener neither fails the action nor silences the others."""
    hub = SiloHub([admin_client], [await probe_key(admin_client)], info={}, server_id=None)
    item = silo.add_item("Orchard")["content_id"]
    heard: list[str] = []

    def broken(profile: str, content: str) -> None:
        raise RuntimeError("listener")

    hub.add_state_listener(broken)
    hub.add_state_listener(lambda profile, content: heard.append(content))

    await hub.set_watched(owner_profile, item, True)

    assert (silo.owner["id"], owner_profile, item) in silo.watched
    assert heard == [item]


def test_a_hub_that_cannot_browse_cannot_write_state() -> None:
    """Watched and favorite belong to a profile, which only a browsing key has."""
    hub = SiloHub([cast(SiloClient, object())], [KeyAccess()], info={}, server_id=None)

    assert not hub.can_write_state
