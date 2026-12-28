"""The config flow, reauthentication, reconfiguration and the options."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.config_entries import SOURCE_USER, ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData, UnknownFlow
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import pytest

from custom_components.silomatic import config_flow
from custom_components.silomatic.api import SiloClient, SiloError
from tests.fake_silo import MONITOR_SCOPES, FakeSilo
from tests.ha.conftest import (
    DOMAIN,
    LIVE_SCOPES,
    SERVER_ID,
    Clock,
    MockConfigEntry,
    choice,
    make_entry,
    poll,
    settle,
    setup_entry,
    wait_for,
)
from tests.ha.test_calendar import calendars
from tests.ha.test_launch import add_launcher

FLOW_URL = "/api/config/config_entries/flow"


async def start(hass: HomeAssistant) -> Any:
    """Open the form a user sees after picking the integration."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert not result["errors"]
    return result


async def submit(hass: HomeAssistant, result: Any, **fields: Any) -> Any:
    """Send a form with only these fields, as the frontend leaves out empty ones."""
    result = await hass.config_entries.flow.async_configure(result["flow_id"], fields)
    await hass.async_block_till_done()
    return result


def fields_of(result: Any) -> set[str]:
    """Names of the fields a form shows."""
    return {str(getattr(marker, "schema", marker)) for marker in result["data_schema"].schema}


def created(result: Any) -> ConfigEntry:
    """The entry a flow ended with, which has to be loaded."""
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    return entry


# ------------------------------------------------------------------- first setup


async def test_an_administrator_key_and_a_created_key(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The offer to create the second key is taken."""
    result = await submit(hass, await start(hass), url=f"{silo.url}/", api_key=f" {admin_key} ")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "monitor_key"
    assert fields_of(result) == {"secondary_api_key", "create_monitor_key"}

    result = await submit(hass, result, create_monitor_key=True)

    entry = created(result)
    (key,) = [key for key in silo.keys.values() if key.secret != admin_key]
    assert key.scopes == LIVE_SCOPES
    assert key.label == "Home Assistant (Silomatic)"
    assert entry.title == "Silo"
    assert entry.unique_id == SERVER_ID
    assert dict(entry.data) == {
        "url": silo.url,
        "api_key": admin_key,
        "verify_ssl": True,
        "server_id": SERVER_ID,
        "secondary_api_key": key.secret,
        "created_key_id": key.key_id,
    }
    assert dict(entry.options) == {"profile_id": silo.profiles[silo.owner["id"]][0]["id"]}


async def test_an_administrator_key_alone(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Both offers of the second step can be left out."""
    result = await submit(hass, await start(hass), url=silo.url, api_key=admin_key, name="Cinema")
    assert result["step_id"] == "monitor_key"

    entry = created(await submit(hass, result))

    assert entry.title == "Cinema"
    assert "secondary_api_key" not in entry.data
    assert "created_key_id" not in entry.data
    assert list(silo.keys) == [admin_key]


async def test_an_administrator_key_and_a_pasted_key(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, live_key: str
) -> None:
    """A key the user made is used, and is not one to delete later."""
    result = await submit(hass, await start(hass), url=silo.url, api_key=admin_key)

    # A pasted key wins over the box.
    entry = created(await submit(hass, result, secondary_api_key=live_key, create_monitor_key=True))

    assert entry.data["secondary_api_key"] == live_key
    assert "created_key_id" not in entry.data
    assert set(silo.keys) == {admin_key, live_key}


async def test_a_monitoring_key_and_a_user_key(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The second key adds the catalog, seen by a profile the user picks."""
    viewer = silo.add_user("ines", profiles=("Ines", "Ben"))
    monitor = silo.add_key(scopes=MONITOR_SCOPES)
    user = silo.add_key(user=viewer, scopes=("catalog:read",))
    result = await submit(hass, await start(hass), url=silo.url, api_key=monitor)
    assert result["step_id"] == "second_key"
    assert fields_of(result) == {"secondary_api_key"}

    result = await submit(hass, result, secondary_api_key="sa_fake_wrong")
    assert result["errors"] == {"base": "invalid_auth"}

    result = await submit(hass, result, secondary_api_key=user)
    assert result["step_id"] == "profile"

    ben = silo.profiles[viewer["id"]][1]["id"]
    entry = created(await submit(hass, result, profile_id=ben))

    assert entry.data["api_key"] == monitor
    assert entry.data["secondary_api_key"] == user
    assert dict(entry.options) == {"profile_id": ben}
    assert entry.runtime_data.hub.profile_id == ben


async def test_a_monitoring_key_alone(hass: HomeAssistant, silo: FakeSilo) -> None:
    """Without the catalog there is no profile to pick."""
    monitor = silo.add_key(scopes=MONITOR_SCOPES)
    result = await submit(hass, await start(hass), url=silo.url, api_key=monitor)

    entry = created(await submit(hass, result))

    assert dict(entry.options) == {}
    assert "secondary_api_key" not in entry.data


async def test_the_profile_must_be_one_of_the_list(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The selector refuses what it did not offer."""
    silo.add_profile("Kids")
    result = await submit(hass, await start(hass), url=silo.url, api_key=admin_key)
    result = await submit(hass, result)
    assert result["step_id"] == "profile"

    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"profile_id": "somebody-else"}
        )

    # The default is taken when the form is sent as it was shown.
    entry = created(await submit(hass, result))
    assert entry.options["profile_id"] == silo.profiles[silo.owner["id"]][0]["id"]


@pytest.mark.parametrize(
    ("problem", "error"),
    [
        ("scheme", "invalid_url"),
        ("empty", "invalid_url"),
        ("website", "not_silo"),
        ("old_api", "not_silo"),
        ("key", "invalid_auth"),
        ("blank_key", "invalid_auth"),
        ("moved", "redirected"),
        ("down", "cannot_connect"),
        ("throttled", "cannot_connect"),
        ("powerless", "insufficient_permissions"),
    ],
)
async def test_errors_of_the_first_form(
    hass: HomeAssistant,
    silo: FakeSilo,
    admin_key: str,
    problem: str,
    error: str,
) -> None:
    """Each mistake has its message, and the form can be sent again."""
    fields = {"url": silo.url, "api_key": admin_key}
    if problem == "scheme":
        fields["url"] = "ftp://silo.local"
    elif problem == "empty":
        fields["url"] = " "
    elif problem == "website":
        silo.respond("/system/info", "<html>hello</html>")
    elif problem == "old_api":
        silo.respond("/system/info", {**silo.system_info, "api_major": 1})
    elif problem == "key":
        fields["api_key"] = "sa_fake_unknown"
    elif problem == "blank_key":
        fields["api_key"] = "  "
    elif problem == "moved":
        silo.redirect_to = "http://127.0.0.1:9/elsewhere"
    elif problem == "down":
        silo.fail("*", 503)
    elif problem == "throttled":
        silo.rate_limit("*", 60)
    elif problem == "powerless":
        viewer = silo.add_user("ines", profiles=("Ines",))
        fields["api_key"] = silo.add_key(user=viewer, scopes=("requests",))

    result = await submit(hass, await start(hass), **fields)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": error}

    silo.clear_faults()
    silo.redirect_to = None
    result = await submit(hass, result, url=silo.url, api_key=admin_key)
    assert result["step_id"] == "monitor_key"


async def test_an_unexpected_answer_is_an_unknown_error(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What no other message fits still ends in a form and not in a crash."""

    async def surprise(*args: Any, **kwargs: Any) -> None:
        raise SiloError("surprise")

    monkeypatch.setattr(config_flow, "build_hub", surprise)

    result = await submit(hass, await start(hass), url=silo.url, api_key=admin_key)

    assert result["errors"] == {"base": "unknown"}


@pytest.mark.parametrize("missing", ["url", "api_key"])
async def test_address_and_key_are_required(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, missing: str
) -> None:
    """The schema of the first form holds without the frontend's help."""
    fields = {"url": silo.url, "api_key": admin_key}
    del fields[missing]
    result = await start(hass)

    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(result["flow_id"], fields)


async def test_the_same_server_is_added_once(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The server's own id counts, not the address."""
    make_entry(silo, admin_key).add_to_hass(hass)

    result = await submit(hass, await start(hass), url=silo.url, api_key=admin_key)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


# --------------------------------------------------------- creating the second key


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ("refused", "create_key_failed"),
        ("redirected", "create_key_failed"),
        ("server error", "create_key_unknown"),
        ("lost", "create_key_unknown"),
        ("without key", "create_key_unknown"),
    ],
)
async def test_a_key_that_could_not_be_created(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, answer: str, error: str
) -> None:
    """After an answer that never came the key may exist, and the user is told so."""
    result = await submit(hass, await start(hass), url=silo.url, api_key=admin_key)
    path = "/admin/api-keys"
    if answer == "refused":
        silo.fail(path, 403)
    elif answer == "redirected":
        silo.respond(path, status=307, headers={"Location": f"{silo.url}/login"})
    elif answer == "server error":
        silo.fail(path, 500)
    elif answer == "lost":
        silo.drop(path, after=True)
    else:
        silo.respond(path, {"id": "77"}, status=201)

    result = await submit(hass, result, create_monitor_key=True)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "monitor_key"
    assert result["errors"] == {"base": error}

    silo.clear_faults()
    assert "created_key_id" in created(await submit(hass, result, create_monitor_key=True)).data


async def test_a_created_key_is_kept_for_the_retry(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """A check that fails after the key was made must not make a second one."""
    result = await submit(hass, await start(hass), url=silo.url, api_key=admin_key)
    silo.fail("/system/info", 503)

    result = await submit(hass, result, create_monitor_key=True)
    assert result["errors"] == {"base": "cannot_connect"}

    silo.clear_faults()
    entry = created(await submit(hass, result, create_monitor_key=True))
    assert len(silo.requests_to("/admin/api-keys", method="POST")) == 1
    assert entry.data["created_key_id"] == silo.keys[entry.data["secondary_api_key"]].key_id


async def created_but_unused(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> Any:
    """The form after a key was created and the check of it failed."""
    result = await submit(hass, await start(hass), url=silo.url, api_key=admin_key)
    silo.fail("/system/info", 503)
    result = await submit(hass, result, create_monitor_key=True)
    assert result["errors"] == {"base": "cannot_connect"}
    assert len(silo.keys) == 2
    silo.clear_faults()
    return result


def warnings_of(caplog: pytest.LogCaptureFixture) -> list[str]:
    """What the integration complained about."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.silomatic")
        and record.levelno >= logging.WARNING
    ]


async def test_a_closed_form_deletes_the_created_key(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, caplog: pytest.LogCaptureFixture
) -> None:
    """A key that nothing uses must not stay valid on the server."""
    result = await created_but_unused(hass, silo, admin_key)

    hass.config_entries.flow.async_abort(result["flow_id"])
    await settle(hass)

    assert list(silo.keys) == [admin_key]
    assert warnings_of(caplog) == []


async def test_a_pasted_key_deletes_the_created_one(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, live_key: str
) -> None:
    """The user went on with a key of their own."""
    result = await submit(hass, await start(hass), url=silo.url, api_key=admin_key)
    silo.fail("/system/info", 503)
    result = await submit(hass, result, create_monitor_key=True)
    assert len(silo.keys) == 3
    silo.clear_faults()

    entry = created(await submit(hass, result, secondary_api_key=live_key))
    await settle(hass)

    assert set(silo.keys) == {admin_key, live_key}
    assert entry.data["secondary_api_key"] == live_key
    assert "created_key_id" not in entry.data


async def test_a_created_key_that_cannot_be_deleted_is_named(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, caplog: pytest.LogCaptureFixture
) -> None:
    """One warning, with the label to look for and without the key."""
    result = await created_but_unused(hass, silo, admin_key)
    caplog.clear()
    silo.fail("/admin/api-keys/*", 503, method="DELETE")

    hass.config_entries.flow.async_abort(result["flow_id"])
    await settle(hass)

    (warning,) = warnings_of(caplog)
    assert "Home Assistant (Silomatic)" in warning
    assert not any(key in caplog.text for key in silo.keys)


async def test_a_form_closed_while_the_key_is_created(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server's answer comes too late for the flow, but not for the clean-up."""
    result = await submit(hass, await start(hass), url=silo.url, api_key=admin_key)
    asked, answer = asyncio.Event(), asyncio.Event()
    create = SiloClient.create_admin_api_key

    async def slowly(client: SiloClient, *args: Any) -> Any:
        document = await create(client, *args)
        asked.set()
        await answer.wait()
        return document

    monkeypatch.setattr(SiloClient, "create_admin_api_key", slowly)
    step = asyncio.create_task(
        hass.config_entries.flow.async_configure(result["flow_id"], {"create_monitor_key": True})
    )
    await wait_for(asked.is_set, "the request for the key")
    hass.config_entries.flow.async_abort(result["flow_id"])
    answer.set()

    with pytest.raises(UnknownFlow):
        await step
    await settle(hass)
    assert list(silo.keys) == [admin_key]
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_a_used_key_stays(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """The end of a flow that worked deletes nothing."""
    result = await submit(hass, await start(hass), url=silo.url, api_key=admin_key)

    entry = created(await submit(hass, result, create_monitor_key=True))
    await settle(hass)

    assert set(silo.keys) == {admin_key, entry.data["secondary_api_key"]}
    assert not silo.requests_to("/admin/api-keys/*", method="DELETE")


# ---------------------------------------------------------------- reauthentication


async def test_reauth_with_a_new_key(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The new key replaces the rejected one and the entry loads."""
    entry = await setup_entry(hass, make_entry(silo, "sa_fake_revoked"))
    assert entry.state is ConfigEntryState.SETUP_ERROR
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    key = silo.add_key()

    result = await submit(hass, flow, api_key="sa_fake_still_wrong")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "invalid_auth"}

    result = await submit(hass, result, api_key=key)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data["api_key"] == key
    assert entry.data["url"] == silo.url


async def test_reauth_replaces_only_the_second_key(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, live_key: str
) -> None:
    """A field left empty keeps the stored key."""
    entry = await setup_entry(hass, make_entry(silo, admin_key, "sa_fake_revoked"))
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)

    result = await submit(hass, flow)
    assert result["errors"] == {"base": "invalid_auth"}
    assert "remove_secondary_api_key" in fields_of(result)
    result = await submit(hass, result, secondary_api_key=live_key)

    assert result["reason"] == "reauth_successful"
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data["api_key"] == admin_key
    assert entry.data["secondary_api_key"] == live_key


async def test_reauth_can_drop_the_second_key(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """A second key that was deleted on the server need not be replaced."""
    entry = await setup_entry(hass, make_entry(silo, admin_key, "sa_fake_revoked"))
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)

    result = await submit(hass, flow, remove_secondary_api_key=True)

    assert result["reason"] == "reauth_successful"
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert not entry.data.get("secondary_api_key")


async def test_the_box_to_remove_needs_a_second_key(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """There is nothing to remove from an entry with one key."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))

    result = await entry.start_reauth_flow(hass)

    assert result["step_id"] == "reauth_confirm"
    assert fields_of(result) == {"api_key", "secondary_api_key"}


async def test_reauth_refuses_another_server(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """A key of another server on the same address must not take the entry over."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    result = await entry.start_reauth_flow(hass)
    silo.identity["server_id"] = "silo-fake-other"

    result = await submit(hass, result, api_key=admin_key)

    assert result["errors"] == {"base": "wrong_server"}


# ------------------------------------------------------------------ reconfigure


async def test_reconfigure_changes_the_address(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, live_key: str
) -> None:
    """The keys are kept when their fields are left empty."""
    entry = await setup_entry(hass, make_entry(silo, admin_key, live_key, created_key_id="9"))
    async with FakeSilo(base_path="/silo") as moved:
        moved.keys = silo.keys
        moved.users = silo.users
        moved.profiles = silo.profiles

        result = await entry.start_reconfigure_flow(hass)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "reconfigure"
        assert fields_of(result) == {
            "url",
            "api_key",
            "secondary_api_key",
            "remove_secondary_api_key",
            "verify_ssl",
        }
        result = await submit(hass, result, url=moved.url, verify_ssl=False)

        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"
        await settle(hass)
        assert entry.state is ConfigEntryState.LOADED
        assert dict(entry.data) == {
            "url": moved.url,
            "api_key": admin_key,
            "secondary_api_key": live_key,
            "verify_ssl": False,
            "server_id": SERVER_ID,
            "created_key_id": "9",
        }
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("problem", "error"),
    [
        ("scheme", "invalid_url"),
        ("other", "wrong_server"),
        ("moved", "redirected"),
        ("down", "cannot_connect"),
    ],
)
async def test_errors_of_the_reconfigure_form(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, problem: str, error: str
) -> None:
    """A mistake leaves the entry as it was."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    before = dict(entry.data)
    result = await entry.start_reconfigure_flow(hass)
    url = silo.url
    if problem == "scheme":
        url = "ftp://silo.local"
    elif problem == "other":
        silo.identity["server_id"] = "silo-fake-other"
    elif problem == "moved":
        silo.redirect_to = "http://127.0.0.1:9"
    else:
        silo.fail("*", 503)

    result = await submit(hass, result, url=url)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["errors"] == {"base": error}
    assert dict(entry.data) == before


async def test_reconfigure_removes_the_second_key(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, live_key: str
) -> None:
    """The box works here as well, and live updates go with the key."""
    entry = await setup_entry(hass, make_entry(silo, admin_key, live_key))
    assert entry.runtime_data.realtime is not None

    result = await submit(
        hass,
        await entry.start_reconfigure_flow(hass),
        url=silo.url,
        remove_secondary_api_key=True,
    )

    assert result["reason"] == "reconfigure_successful"
    await settle(hass)
    assert not entry.data.get("secondary_api_key")
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.realtime is None


@pytest.mark.parametrize("how", ["replaced", "removed"])
async def test_a_created_key_that_was_replaced_is_deleted(
    hass: HomeAssistant,
    silo: FakeSilo,
    admin_key: str,
    live_key: str,
    how: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The entry works without it, so it has to go from the server and the entry."""
    key_id = silo.keys[live_key].key_id
    entry = await setup_entry(hass, make_entry(silo, admin_key, live_key, created_key_id=key_id))
    own = silo.add_key(scopes=LIVE_SCOPES, label="mine")
    fields = {"secondary_api_key": own} if how == "replaced" else {"remove_secondary_api_key": True}

    result = await submit(
        hass, await entry.start_reconfigure_flow(hass), url=silo.url, verify_ssl=True, **fields
    )

    assert result["reason"] == "reconfigure_successful"
    await settle(hass)
    assert set(silo.keys) == {admin_key, own}
    assert "created_key_id" not in entry.data
    assert entry.data["secondary_api_key"] == (own if how == "replaced" else None)
    assert entry.state is ConfigEntryState.LOADED
    # The old socket was closed first, so nobody is asked for a new key.
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert warnings_of(caplog) == []


async def test_reauth_deletes_the_replaced_key_too(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, live_key: str
) -> None:
    """The new first key is no administrator's, so the old one deletes."""
    created_key = silo.add_key(scopes=LIVE_SCOPES)
    key_id = silo.keys[created_key].key_id
    entry = await setup_entry(hass, make_entry(silo, admin_key, created_key, created_key_id=key_id))

    result = await submit(
        hass,
        await entry.start_reauth_flow(hass),
        api_key=live_key,
        remove_secondary_api_key=True,
    )

    assert result["reason"] == "reauth_successful"
    await settle(hass)
    assert set(silo.keys) == {admin_key, live_key}
    assert "created_key_id" not in entry.data
    assert [
        (request.bearer, request.status)
        for request in silo.requests_to("/admin/api-keys/*", method="DELETE")
    ] == [(live_key, 403), (admin_key, 204)]


async def test_a_replaced_key_that_stays_is_remembered(
    hass: HomeAssistant,
    silo: FakeSilo,
    admin_key: str,
    live_key: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Removing the entry tries once more, so the id is kept."""
    key_id = silo.keys[live_key].key_id
    entry = await setup_entry(hass, make_entry(silo, admin_key, live_key, created_key_id=key_id))
    silo.fail("/admin/api-keys/*", 503, method="DELETE")

    await submit(
        hass,
        await entry.start_reconfigure_flow(hass),
        url=silo.url,
        remove_secondary_api_key=True,
    )
    await settle(hass)

    (warning,) = warnings_of(caplog)
    assert "Home Assistant (Silomatic)" in warning
    assert entry.data["created_key_id"] == key_id
    silo.clear_faults()
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert live_key not in silo.keys


async def test_reconfigure_offers_to_create_the_second_key(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Whoever left it out in the first setup gets the offer again."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert entry.runtime_data.realtime is None
    result = await submit(hass, await entry.start_reconfigure_flow(hass), url=silo.url)
    assert result["step_id"] == "monitor_key"
    assert fields_of(result) == {"secondary_api_key", "create_monitor_key"}

    result = await submit(hass, result, create_monitor_key=True)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await settle(hass)
    (key,) = [key for key in silo.keys.values() if key.secret != admin_key]
    assert entry.data["secondary_api_key"] == key.secret
    assert entry.data["created_key_id"] == key.key_id
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.realtime is not None


async def test_the_offer_of_a_second_key_can_be_left_out(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The rest of the change is stored all the same."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    result = await submit(
        hass, await entry.start_reconfigure_flow(hass), url=silo.url, verify_ssl=False
    )

    result = await submit(hass, result)

    assert result["reason"] == "reconfigure_successful"
    await settle(hass)
    assert entry.data["verify_ssl"] is False
    assert not entry.data.get("secondary_api_key")
    assert list(silo.keys) == [admin_key]


# --------------------------------------------------------------------- options


async def open_menu(hass: HomeAssistant, entry: MockConfigEntry, choice: str) -> Any:
    """Open the options and choose an entry of their menu."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "init"
    assert result["menu_options"] == ["general", "tv"]
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": choice}
    )


async def open_options(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    """Open the form with the general options."""
    result = await open_menu(hass, entry, "general")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "general"
    return result


async def test_options_reload_the_entry(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """New options are stored, and used without a restart."""
    kids = silo.add_profile("Kids")["id"]
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    before = entry.runtime_data
    result = await open_options(hass, entry)
    assert fields_of(result) == {
        "scan_interval",
        "profile_players",
        "device_players",
        "profile_id",
        "dashboard_profiles",
        "public_url",
    }

    # The number field of the frontend sends what may be a float.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "scan_interval": 30.0,
            "profile_players": False,
            "device_players": True,
            "profile_id": kids,
        },
    )
    await hass.async_block_till_done()
    await settle(hass)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert dict(entry.options) == {
        "scan_interval": 30,
        "profile_players": False,
        "device_players": True,
        "profile_id": kids,
        **choice(silo.owner, *(row["id"] for row in silo.profiles[silo.owner["id"]])),
    }
    assert isinstance(entry.options["scan_interval"], int)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not before
    assert entry.runtime_data.sessions.update_interval.total_seconds() == 30
    assert entry.runtime_data.hub.profile_id == kids
    # The players of the profiles are gone, not just unavailable.
    assert hass.states.get("media_player.silomatic_marta") is None
    assert hass.states.get("notify.silomatic_marta") is None
    assert hass.states.get("notify.silomatic_all_screens") is not None


async def test_options_with_their_defaults(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """An empty form stores the defaults, and one profile leaves nothing to pick."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    result = await open_options(hass, entry)
    assert fields_of(result) == {
        "scan_interval",
        "profile_players",
        "device_players",
        "dashboard_profiles",
        "public_url",
    }

    await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert dict(entry.options) == {
        "scan_interval": 10,
        "profile_players": True,
        "device_players": True,
        **choice(silo.owner, silo.profiles[silo.owner["id"]][0]["id"]),
    }


def field_of(result: Any, name: str) -> tuple[Any, Any]:
    """Marker and selector of a form field."""
    return next(
        (marker, selector)
        for marker, selector in result["data_schema"].schema.items()
        if str(marker.schema) == name
    )


async def test_profiles_for_the_dashboard(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """A PIN keeps a profile off the dashboard until somebody ticks it."""
    marta = silo.profiles[silo.owner["id"]][0]["id"]
    ben = silo.add_profile("Ben", has_pin=True)["id"]
    entry = await setup_entry(hass, make_entry(silo, admin_key))

    result = await open_options(hass, entry)
    marker, selector = field_of(result, "dashboard_profiles")
    assert marker.default() == [marta]
    assert selector.config["multiple"] is True
    assert selector.config["options"] == [
        {"value": marta, "label": "Marta"},
        {"value": ben, "label": "Ben (PIN)"},
    ]

    await hass.config_entries.options.async_configure(
        result["flow_id"], {"dashboard_profiles": [ben]}
    )
    await settle(hass)
    assert entry.options["dashboard_profiles"] == [ben]
    known = {"account": silo.owner["id"], "with_pin": [ben]}
    assert entry.options["dashboard_profiles_known"] == known
    assert await released(entry) == {ben}

    # The choice is shown again, and nobody is a choice as well.
    result = await open_options(hass, entry)
    assert field_of(result, "dashboard_profiles")[0].default() == [ben]
    await hass.config_entries.options.async_configure(result["flow_id"], {"dashboard_profiles": []})
    await settle(hass)
    assert entry.options["dashboard_profiles"] == []
    assert field_of(await open_options(hass, entry), "dashboard_profiles")[0].default() == []


async def released(entry: MockConfigEntry) -> set[str]:
    """Profiles whose library is shown right now."""
    return await entry.runtime_data.reader.released(entry.options)


async def save(hass: HomeAssistant, entry: MockConfigEntry, **fields: Any) -> Any:
    """Open the general options and save them. Returns the form that was shown."""
    form = await open_options(hass, entry)
    result = await hass.config_entries.options.async_configure(form["flow_id"], fields)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    return form


@pytest.mark.parametrize("saved_before", [False, True])
async def test_a_pin_set_later_is_not_overruled_by_saving_the_options(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, saved_before: bool
) -> None:
    """The form shows what is true now, not what was true at the start."""
    marta = silo.profiles[silo.owner["id"]][0]["id"]
    ben = silo.add_profile("Ben")
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    if saved_before:
        await save(hass, entry)
        assert entry.options["dashboard_profiles"] == [marta, ben["id"]]
    assert await released(entry) == {marta, ben["id"]}

    ben["has_pin"] = True
    for interval in (30, 40):
        form = await save(hass, entry, scan_interval=interval)
        marker, selector = field_of(form, "dashboard_profiles")
        assert marker.default() == [marta]
        assert selector.config["options"][1] == {"value": ben["id"], "label": "Ben (PIN)"}
        assert await released(entry) == {marta}

    # Ticked with its PIN, it is shown, and stays so when something else is saved.
    await save(hass, entry, dashboard_profiles=[marta, ben["id"]])
    assert await released(entry) == {marta, ben["id"]}
    form = await save(hass, entry, scan_interval=50)
    assert field_of(form, "dashboard_profiles")[0].default() == [marta, ben["id"]]
    assert await released(entry) == {marta, ben["id"]}


async def test_a_pin_set_after_the_choice_hides_the_profile(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Until somebody ticks it again and so accepts the PIN."""
    ben = silo.add_profile("Ben")
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    await save(hass, entry, dashboard_profiles=[ben["id"]])
    assert await released(entry) == {ben["id"]}

    ben["has_pin"] = True
    assert await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert await released(entry) == set()

    await save(hass, entry, dashboard_profiles=[ben["id"]])
    assert await released(entry) == {ben["id"]}


async def test_the_form_uses_the_last_reading_when_silo_does_not_answer(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, clock: Clock
) -> None:
    marta = silo.profiles[silo.owner["id"]][0]["id"]
    ben = silo.add_profile("Ben")
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    ben["has_pin"] = True
    silo.fail("/profiles", 503)
    # Nothing but the reading of the start is known yet.
    marker, _ = field_of(await open_options(hass, entry), "dashboard_profiles")
    assert marker.default() == [marta, ben["id"]]

    silo.clear_faults()
    clock.move(601)
    assert await released(entry) == {marta}
    silo.fail("/profiles", 503)

    marker, selector = field_of(await open_options(hass, entry), "dashboard_profiles")

    assert marker.default() == [marta]
    assert selector.config["options"][1]["label"] == "Ben (PIN)"


async def test_a_choice_does_not_follow_to_another_account(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    """There the same id is another person."""
    anna = silo.add_user("anna", profiles=("Anna",))
    ines = silo.add_user("ines", profiles=("Ines",))
    for user, name in ((anna, "Ben"), (ines, "Tom")):
        silo.add_profile(name, user=user, profile_id="profile-same", has_pin=True)
    options = choice(anna, "profile-same", with_pin=["profile-same"])
    entry = await setup_entry(hass, make_entry(silo, silo.add_key(user=anna), options=options))
    assert await released(entry) == {"profile-same"}

    result = await submit(
        hass,
        await entry.start_reconfigure_flow(hass),
        url=silo.url,
        api_key=silo.add_key(user=ines),
    )
    assert result["reason"] == "reconfigure_successful"
    await settle(hass)

    shown = silo.profiles[ines["id"]][0]["id"]
    assert await released(entry) == {shown}
    form = await save(hass, entry)
    assert field_of(form, "dashboard_profiles")[0].default() == [shown]
    assert entry.options["dashboard_profiles_known"] == {"account": ines["id"], "with_pin": []}
    assert await released(entry) == {shown}


async def test_a_choice_of_calendars_does_not_follow_to_another_account(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    anna = silo.add_user("anna", profiles=("Anna",))
    ines = silo.add_user("ines", profiles=("Ines",))
    for user, name in ((anna, "Ben"), (ines, "Tom")):
        silo.add_profile(name, user=user, profile_id="profile-same", has_pin=True)
    options = choice(anna, "profile-same", with_pin=["profile-same"], option="calendar_profiles")
    entry = await setup_entry(
        hass, make_entry(silo, live_key, silo.add_key(user=anna), options=options)
    )
    assert calendars(hass, entry) == {"calendar.silomatic_ben"}

    result = await submit(
        hass,
        await entry.start_reconfigure_flow(hass),
        url=silo.url,
        secondary_api_key=silo.add_key(user=ines),
    )
    assert result["reason"] == "reconfigure_successful"
    await settle(hass)

    assert calendars(hass, entry) == {"calendar.silomatic_ines"}


async def test_a_pin_set_later_closes_a_calendar_of_a_second_account(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """Saving another option does not open it again. Ticking the profile does."""
    viewer = silo.add_user("ines", profiles=("Ines",))
    ines = silo.profiles[viewer["id"]][0]["id"]
    ben = silo.add_profile("Ben", user=viewer)
    entry = await setup_entry(hass, make_entry(silo, live_key, silo.add_key(user=viewer)))
    assert calendars(hass, entry) == {"calendar.silomatic_ines", "calendar.silomatic_ben"}

    ben["has_pin"] = True
    for interval in (30, 40):
        form = await save(hass, entry, scan_interval=interval)
        marker, selector = field_of(form, "calendar_profiles")
        assert marker.default() == [ines]
        assert selector.config["options"][1] == {"value": ben["id"], "label": "Ben (PIN)"}
        assert calendars(hass, entry) == {"calendar.silomatic_ines"}

    await save(hass, entry, calendar_profiles=[ines, ben["id"]])
    known = {"account": viewer["id"], "with_pin": [ben["id"]]}
    assert entry.options["calendar_profiles_known"] == known
    assert calendars(hass, entry) == {"calendar.silomatic_ines", "calendar.silomatic_ben"}
    await save(hass, entry, scan_interval=50)
    assert calendars(hass, entry) == {"calendar.silomatic_ines", "calendar.silomatic_ben"}


async def test_profiles_for_the_calendars_of_a_second_account(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """Saving any other option leaves them as they are."""
    marta = silo.profiles[silo.owner["id"]][0]["id"]
    viewer = silo.add_user("ines", profiles=("Ines",))
    ines = silo.profiles[viewer["id"]][0]["id"]
    ben = silo.add_profile("Ben", user=viewer, has_pin=True)["id"]
    entry = await setup_entry(hass, make_entry(silo, live_key, silo.add_key(user=viewer)))
    assert calendars(hass, entry) == {"calendar.silomatic_ines"}

    result = await open_options(hass, entry)
    marker, selector = field_of(result, "calendar_profiles")
    assert marker.default() == [ines]
    assert selector.config["multiple"] is True
    assert selector.config["options"] == [
        {"value": ines, "label": "Ines"},
        {"value": ben, "label": "Ben (PIN)"},
    ]
    assert field_of(result, "dashboard_profiles")[1].config["options"] == [
        {"value": marta, "label": "Marta"}
    ]
    await hass.config_entries.options.async_configure(result["flow_id"], {"scan_interval": 30})
    await settle(hass)
    assert entry.options["dashboard_profiles"] == [marta]
    assert entry.options["calendar_profiles"] == [ines]
    assert calendars(hass, entry) == {"calendar.silomatic_ines"}

    result = await open_options(hass, entry)
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"calendar_profiles": [ben]}
    )
    await settle(hass)
    assert calendars(hass, entry) == {"calendar.silomatic_ben"}

    result = await open_options(hass, entry)
    await hass.config_entries.options.async_configure(result["flow_id"], {"calendar_profiles": []})
    await settle(hass)
    assert calendars(hass, entry) == set()
    assert field_of(await open_options(hass, entry), "calendar_profiles")[0].default() == []


async def test_two_keys_of_one_account_have_one_choice(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, admin_key: str
) -> None:
    """The calendars are those of the profiles for the dashboard."""
    entry = await setup_entry(hass, make_entry(silo, live_key, admin_key))
    result = await open_options(hass, entry)
    assert "dashboard_profiles" in fields_of(result)
    assert "calendar_profiles" not in fields_of(result)

    await hass.config_entries.options.async_configure(result["flow_id"], {"scan_interval": 30})
    await settle(hass)

    assert "calendar_profiles" not in entry.options
    assert calendars(hass, entry) == {"calendar.silomatic_marta"}


async def test_a_released_profile_that_was_deleted(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The form can still be saved."""
    marta = silo.profiles[silo.owner["id"]][0]["id"]
    entry = await setup_entry(
        hass, make_entry(silo, admin_key, options=choice(silo.owner, marta, "gone"))
    )
    result = await open_options(hass, entry)

    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    await settle(hass)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["dashboard_profiles"] == [marta]


async def test_a_key_without_the_catalog_releases_nobody(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    """There is no library to show."""
    entry = await setup_entry(hass, make_entry(silo, silo.add_key(scopes=MONITOR_SCOPES)))

    assert "dashboard_profiles" not in fields_of(await open_options(hass, entry))


async def test_the_address_for_the_browser(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """Checked like the server address, never asked for, and gone when emptied."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    result = await open_options(hass, entry)

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 30, "public_url": "ftp://silo.example.org"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"public_url": "invalid_url"}
    # What was entered stays in the form.
    assert field_of(result, "scan_interval")[0].description == {"suggested_value": 30}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"public_url": " https://silo.example.org/media/ "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    assert entry.options["public_url"] == "https://silo.example.org/media"

    result = await open_options(hass, entry)
    assert field_of(result, "public_url")[0].description == {
        "suggested_value": "https://silo.example.org/media"
    }
    await hass.config_entries.options.async_configure(result["flow_id"], {})
    await settle(hass)
    assert "public_url" not in entry.options


@pytest.mark.parametrize("seconds", [4, 301])
async def test_the_polling_interval_has_limits(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, seconds: int
) -> None:
    """The form refuses an interval that would flood the server or miss everything."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    result = await open_options(hass, entry)

    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {"scan_interval": seconds}
        )


async def test_options_of_an_entry_that_is_not_loaded(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The form opens while the server is down."""
    silo.fail("*", 503)
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert entry.state is ConfigEntryState.SETUP_RETRY

    result = await open_options(hass, entry)

    assert fields_of(result) == {
        "scan_interval",
        "profile_players",
        "device_players",
        "public_url",
    }


# --------------------------------------------------------------- play on a TV


async def with_tv(hass: HomeAssistant, silo: FakeSilo, **options: Any) -> MockConfigEntry:
    """An entry that knows a tablet and a TV."""
    silo.add_device("Attic tablet", device_id="tab-1")
    silo.add_device("Living room TV", device_id="tv-1")
    silo.add_session(device_id="tab-1", device_platform="ios")
    silo.add_session(device_id="tv-1", device_platform="tvos", client_ip="192.0.2.10")
    return await setup_entry(hass, make_entry(silo, silo.add_key(), options=options))


async def choose_tv(hass: HomeAssistant, entry: MockConfigEntry, device_id: str = "tv-1") -> Any:
    """Go on to the form that asks for the launcher."""
    result = await open_menu(hass, entry, "tv")
    assert result["step_id"] == "tv"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"device": device_id}
    )
    assert result["step_id"] == "launcher"
    return result


async def test_a_tv_is_paired_and_the_pairing_ended(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The other options stay, and so does the pairing when those are saved."""
    entry = await with_tv(hass, silo, scan_interval=30)
    launcher = add_launcher(hass, "apple_tv")

    result = await open_menu(hass, entry, "tv")
    _, selector = field_of(result, "device")
    assert selector.config["options"] == [
        {"value": "tv-1", "label": "Living room TV"},
        {"value": "tab-1", "label": "Attic tablet"},
    ]
    result = await choose_tv(hass, entry)
    assert result["description_placeholders"] == {"device": "Living room TV"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"launcher": launcher}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    pairing = {"tv-1": {"entity_id": launcher}}
    assert dict(entry.options) == {"scan_interval": 30, "launchers": pairing}

    result = await open_options(hass, entry)
    await hass.config_entries.options.async_configure(result["flow_id"], {"scan_interval": 20})
    await settle(hass)
    assert entry.options["launchers"] == pairing

    # The pairing is shown in the list and in the field, and an empty field ends it.
    result = await open_menu(hass, entry, "tv")
    assert field_of(result, "device")[1].config["options"][0]["label"] == (
        f"Living room TV → {launcher}"
    )
    result = await choose_tv(hass, entry)
    assert field_of(result, "launcher")[0].description == {"suggested_value": launcher}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    assert "launchers" not in entry.options
    assert entry.options["scan_interval"] == 20


async def test_a_roku_needs_the_id_of_the_app(hass: HomeAssistant, silo: FakeSilo) -> None:
    """It is asked for, never guessed."""
    entry = await with_tv(hass, silo)
    launcher = add_launcher(hass, "roku")
    result = await choose_tv(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"launcher": launcher}
    )
    assert result["step_id"] == "roku_app"
    assert field_of(result, "app_id")[0].description == {"suggested_value": ""}
    for bad in ("", "a b"):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"app_id": bad}
        )
        assert result["errors"] == {"app_id": "invalid_app_id"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"app_id": " 123456 "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    assert entry.options["launchers"] == {"tv-1": {"entity_id": launcher, "app_id": "123456"}}


@pytest.mark.parametrize("platform", ["cast", "silomatic"])
async def test_a_player_that_cannot_open_a_link(
    hass: HomeAssistant, silo: FakeSilo, platform: str
) -> None:
    """The form does not offer it, but a request can name it."""
    entry = await with_tv(hass, silo)
    result = await choose_tv(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"launcher": add_launcher(hass, platform)}
    )
    assert result["errors"] == {"launcher": "invalid_launcher"}


async def test_the_tv_at_the_same_address_is_suggested(hass: HomeAssistant, silo: FakeSilo) -> None:
    """Never stored by itself, and not when two could be meant."""
    entry = await with_tv(hass, silo)
    tv = MockConfigEntry(domain="apple_tv", data={"address": "192.0.2.10"})
    tv.add_to_hass(hass)
    player = er.async_get(hass).async_get_or_create(
        "media_player", "apple_tv", "one", config_entry=tv
    )
    MockConfigEntry(domain="roku", data={"host": "192.0.2.11"}).add_to_hass(hass)

    result = await choose_tv(hass, entry)
    suggestion = {"suggested_value": player.entity_id}
    assert field_of(result, "launcher")[0].description == suggestion
    assert "launchers" not in entry.options
    result = await choose_tv(hass, entry, "tab-1")
    assert field_of(result, "launcher")[0].description == {"suggested_value": None}

    MockConfigEntry(domain="androidtv", data={"host": "192.0.2.10"}).add_to_hass(hass)
    result = await choose_tv(hass, entry)
    assert field_of(result, "launcher")[0].description == {"suggested_value": None}


async def test_no_device_has_played_yet(hass: HomeAssistant, silo: FakeSilo) -> None:
    entry = await setup_entry(hass, make_entry(silo, silo.add_key()))
    result = await open_menu(hass, entry, "tv")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices"


async def test_the_pairing_of_a_removed_device_can_be_ended(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    options = {"launchers": {"gone": {"entity_id": "media_player.old"}}}
    entry = await setup_entry(hass, make_entry(silo, silo.add_key(), options=options))
    result = await choose_tv(hass, entry, "gone")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert dict(entry.options) == {}


# ------------------------------------------------------------ through the frontend


def test_a_client_keeps_the_router_open(aiohttp_client: Any) -> None:
    """The client is Home Assistant's, not the one of pytest-aiohttp.

    Only the first lets an integration register its views after a client has
    connected, which is what happens when somebody adds Silomatic in the interface.
    """
    assert aiohttp_client.__module__.startswith("pytest_homeassistant")


async def test_the_forms_reach_the_frontend(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, hass_client: Any
) -> None:
    """Every form survives the way to the browser and back.

    The frontend gets each schema as JSON, which not every validator can be
    turned into. Only the calls above would not notice.
    """
    from homeassistant.components.config import config_entries as config_api

    kids = silo.add_profile("Kids")["id"]
    assert await async_setup_component(hass, "http", {})
    config_api.async_setup(hass)
    client = await hass_client()

    async def send(path: str, body: dict[str, Any]) -> dict[str, Any]:
        response = await client.post(path, json=body)
        text = await response.text()
        assert response.status == 200, text
        return await response.json()

    def names(form: dict[str, Any]) -> list[str]:
        return [field["name"] for field in form["data_schema"]]

    form = await send(FLOW_URL, {"handler": DOMAIN})
    assert names(form) == ["url", "api_key", "name", "verify_ssl"]
    path = f"{FLOW_URL}/{form['flow_id']}"
    form = await send(
        path, {"url": silo.url, "api_key": admin_key, "name": "Silo", "verify_ssl": True}
    )
    assert names(form) == ["secondary_api_key", "create_monitor_key"]
    form = await send(path, {"create_monitor_key": True})
    assert names(form) == ["profile_id"]
    done = await send(path, {"profile_id": kids})
    assert done["type"] == "create_entry"
    await hass.async_block_till_done()
    (entry,) = hass.config_entries.async_entries(DOMAIN)

    options_url = "/api/config/config_entries/options/flow"
    menu = await send(options_url, {"handler": entry.entry_id})
    assert menu["type"] == "menu"
    form = await send(f"{options_url}/{menu['flow_id']}", {"next_step_id": "general"})
    assert names(form) == [
        "scan_interval",
        "profile_players",
        "device_players",
        "profile_id",
        "dashboard_profiles",
        "public_url",
    ]
    silo.add_session(device_id="tv-1", client_name="Silo TV")
    await poll(hass, entry)
    menu = await send(options_url, {"handler": entry.entry_id})
    path = f"{options_url}/{menu['flow_id']}"
    form = await send(path, {"next_step_id": "tv"})
    assert names(form) == ["device"]
    form = await send(path, {"device": "tv-1"})
    assert names(form) == ["launcher"]
    form = await send(path, {"launcher": add_launcher(hass, "roku")})
    assert names(form) == ["app_id"]
    form = await send(FLOW_URL, {"handler": DOMAIN, "entry_id": entry.entry_id})
    assert form["step_id"] == "reconfigure"
    assert "remove_secondary_api_key" in names(form)
