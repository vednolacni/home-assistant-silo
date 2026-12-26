"""The config flow, reauthentication, reconfiguration and the options."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import SOURCE_USER, ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.setup import async_setup_component
import pytest

from custom_components.siloha import config_flow
from custom_components.siloha.api import SiloError
from tests.fake_silo import MONITOR_SCOPES, FakeSilo
from tests.ha.conftest import (
    DOMAIN,
    LIVE_SCOPES,
    SERVER_ID,
    MockConfigEntry,
    make_entry,
    settle,
    setup_entry,
)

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
    assert key.label == "Home Assistant (SiloHA)"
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


# --------------------------------------------------------------------- options


async def open_options(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    """Open the options form."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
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
    }
    assert isinstance(entry.options["scan_interval"], int)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not before
    assert entry.runtime_data.sessions.update_interval.total_seconds() == 30
    assert entry.runtime_data.hub.profile_id == kids
    # The players of the profiles are gone, not just unavailable.
    assert hass.states.get("media_player.siloha_marta") is None
    assert hass.states.get("notify.siloha_marta") is None
    assert hass.states.get("notify.siloha_all_screens") is not None


async def test_options_with_their_defaults(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """An empty form stores the defaults, and one profile leaves nothing to pick."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    result = await open_options(hass, entry)
    assert fields_of(result) == {"scan_interval", "profile_players", "device_players"}

    await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert dict(entry.options) == {
        "scan_interval": 10,
        "profile_players": True,
        "device_players": True,
    }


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

    assert fields_of(result) == {"scan_interval", "profile_players", "device_players"}


# ------------------------------------------------------------ through the frontend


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

    form = await send("/api/config/config_entries/options/flow", {"handler": entry.entry_id})
    assert names(form) == ["scan_interval", "profile_players", "device_players", "profile_id"]
    form = await send(FLOW_URL, {"handler": DOMAIN, "entry_id": entry.entry_id})
    assert form["step_id"] == "reconfigure"
    assert "remove_secondary_api_key" in names(form)
