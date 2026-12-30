"""The library card on the library entity, for accounts whose key sees no streams.

Only a monitoring key gives profiles a media player, and only an administrator
can have one. Everybody else's card names the event entity of the library.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import pytest

from custom_components.ha_silo.library_watch import LOOK_AGAIN, QUIET_TIME
from tests.core import library_samples as samples
from tests.fake_silo import FakeSilo
from tests.ha.conftest import (
    Clock,
    MockConfigEntry,
    choice,
    entity_ids,
    ha_silo_timers,
    make_entry,
    setup_entry,
)
from tests.ha.test_library_api import (
    COMMANDS,
    WATCHER_TIMER,
    ask,
    ask_well,
    library_requests,
    nothing_waits,
    owner_profile,
    player,
    reason,
    refusal,
    subscribe,
)

LIBRARY = "event.ha_silo_library"
#: What Silo lets an ordinary account choose for a key, as far as it is of use here.
USER_SCOPES = ("catalog:read", "watch:read", "watch:write")


@pytest.fixture(autouse=True)
async def web_server(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The commands are registered where Home Assistant has a web server."""
    samples.fill(silo)
    silo.items[samples.MOVIE]["poster_url"] = silo.add_artwork("tide/poster", b"one")
    assert await async_setup_component(hass, "http", {})


@pytest.fixture
def family(silo: FakeSilo) -> dict[str, Any]:
    """An account that is no administrator, with two profiles."""
    return silo.add_user("ines", profiles=("Ines", "Paolo"))


@pytest.fixture
def user_key(silo: FakeSilo, family: dict[str, Any]) -> str:
    """A key such an account can make for itself."""
    return silo.add_key(user=family, scopes=USER_SCOPES)


def profile_of(silo: FakeSilo, user: dict[str, Any], name: str) -> dict[str, Any]:
    """A profile of an account by its name."""
    return next(row for row in silo.profiles[user["id"]] if row["name"] == name)


# --------------------------------------------------------------------- answers


async def test_a_card_for_an_account_that_is_no_administrator(
    hass: HomeAssistant,
    silo: FakeSilo,
    family: dict[str, Any],
    user_key: str,
    hass_ws_client: Any,
) -> None:
    """There is no player, and every command works as the profile in the options."""
    entry = await setup_entry(hass, make_entry(silo, user_key))
    assert LIBRARY in entity_ids(hass, entry)
    assert not [name for name in entity_ids(hass, entry) if name.startswith("media_player.")]
    client = await hass_ws_client(hass)
    silo.clear_requests()
    for command, fields in COMMANDS.items():
        await ask_well(client, command, LIBRARY, **fields)
    ines = profile_of(silo, family, "Ines")
    assert {request.profile_id for request in library_requests(silo)} == {ines["id"]}
    assert silo.watched == {(family["id"], ines["id"], samples.MOVIE)}

    overview = await ask_well(client, "overview", LIBRARY)
    assert overview["profile"] == {"name": "Ines"}
    assert overview["libraries"]
    assert overview["can_write"] is True


async def test_both_entities_give_the_same_answers(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """Where a profile has a player, it makes no difference which one a card names."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    client = await hass_ws_client(hass)
    requests = {"overview": {"command": "overview"}, **samples.REQUESTS}
    for name, request in requests.items():
        fields = {key: value for key, value in request.items() if key != "command"}
        answers = [
            await ask_well(client, request["command"], entity_id, **fields)
            for entity_id in (LIBRARY, player(hass, entry, silo))
        ]
        assert answers[0] == answers[1], name


async def test_servers_without_players_by_choice(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """An administrator can switch the players of the profiles off."""
    entry = await setup_entry(hass, make_entry(silo, live_key, options={"profile_players": False}))
    assert "media_player.ha_silo_marta" not in entity_ids(hass, entry)
    client = await hass_ws_client(hass)
    assert (await ask_well(client, "items", LIBRARY, source="library"))["items"]


async def test_a_disabled_player_says_nothing_about_the_library(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """Which profiles dashboards may show is decided in the options, and only there."""
    ines = silo.add_profile("Ines")
    entry = await setup_entry(hass, make_entry(silo, live_key))
    entity_id = player(hass, entry, silo, ines)
    disabled = er.RegistryEntryDisabler.USER
    er.async_get(hass).async_update_entity(entity_id, disabled_by=disabled)
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)
    assert await refusal(client, "overview", entity_id) == "not_found"
    for command, fields in COMMANDS.items():
        await ask_well(client, command, LIBRARY, profile="Ines", **fields)

    chosen = choice(silo.owner, owner_profile(silo)["id"])
    hass.config_entries.async_update_entry(entry, options=chosen)
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)
    for command, fields in COMMANDS.items():
        code = await refusal(client, command, LIBRARY, profile="Ines", **fields)
        assert code == "unauthorized", command


# ------------------------------------------------------------- the chosen profile


async def test_another_profile_of_the_account(
    hass: HomeAssistant,
    silo: FakeSilo,
    family: dict[str, Any],
    user_key: str,
    hass_ws_client: Any,
) -> None:
    """Named by its id or its name, in every command."""
    paolo = profile_of(silo, family, "Paolo")
    await setup_entry(hass, make_entry(silo, user_key))
    for wanted in (paolo["id"], "Paolo", "PAOLO"):
        # A new one each time: the last command subscribes to what the next marks.
        client = await hass_ws_client(hass)
        silo.clear_requests()
        silo.watched.clear()
        for command, fields in COMMANDS.items():
            await ask_well(client, command, LIBRARY, profile=wanted, **fields)
        assert {request.profile_id for request in library_requests(silo)} == {paolo["id"]}
        assert silo.watched == {(family["id"], paolo["id"], samples.MOVIE)}
        overview = await ask_well(client, "overview", LIBRARY, profile=wanted)
        assert overview["profile"] == {"name": "Paolo"}

    silo.clear_requests()
    for command, fields in COMMANDS.items():
        assert await refusal(client, command, LIBRARY, profile="Nobody", **fields) == "not_found"
        assert await refusal(client, command, LIBRARY, profile="", **fields) == "invalid_format"
    assert library_requests(silo) == []


async def test_a_player_says_by_itself_whose_library_it_is(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """A profile named next to it changes nothing."""
    silo.add_profile("Ines")
    entry = await setup_entry(hass, make_entry(silo, live_key))
    client = await hass_ws_client(hass)
    entity_id = player(hass, entry, silo)
    overview = await ask_well(client, "overview", entity_id, profile="Ines")
    assert overview["profile"] == {"name": owner_profile(silo)["name"]}


async def test_the_profiles_to_choose_from(
    hass: HomeAssistant,
    silo: FakeSilo,
    family: dict[str, Any],
    user_key: str,
    hass_ws_client: Any,
) -> None:
    """The released ones of the account, also when the one in the options is not."""
    ines, paolo = (profile_of(silo, family, name) for name in ("Ines", "Paolo"))
    silo.add_profile("Private", user=family, has_pin=True)
    entry = await setup_entry(hass, make_entry(silo, user_key))
    client = await hass_ws_client(hass)
    rows = [
        {"id": ines["id"], "name": "Ines", "default": True},
        {"id": paolo["id"], "name": "Paolo", "default": False},
    ]
    assert await ask_well(client, "profiles", LIBRARY) == {"profiles": rows}

    hass.config_entries.async_update_entry(entry, options=choice(family, paolo["id"]))
    await hass.async_block_till_done()
    assert await ask_well(client, "profiles", LIBRARY) == {"profiles": rows[1:]}
    assert await refusal(client, "overview", LIBRARY) == "unauthorized"
    assert await ask_well(client, "overview", LIBRARY, profile="Paolo")


async def test_only_the_library_entity_has_profiles_to_choose_from(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """Every other entity is refused, whoever it belongs to."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    client = await hass_ws_client(hass)
    foreign = er.async_get(hass).async_get_or_create("event", "other", "x").entity_id
    for entity_id in (player(hass, entry, silo), "event.ha_silo_playback", foreign, "event.none"):
        assert await refusal(client, "profiles", entity_id) == "not_found", entity_id


# ------------------------------------------------------------------ who may ask


@pytest.mark.parametrize("command", [*COMMANDS, "profiles"])
async def test_a_user_without_the_right_to_the_library_entity(
    hass: HomeAssistant,
    silo: FakeSilo,
    user_key: str,
    hass_ws_client: Any,
    hass_admin_user: Any,
    command: str,
) -> None:
    """Learns nothing, and Silo is not asked."""
    await setup_entry(hass, make_entry(silo, user_key))
    hass_admin_user.groups = []
    client = await hass_ws_client(hass)
    silo.clear_requests()
    fields = COMMANDS.get(command, {})
    assert await refusal(client, command, LIBRARY, **fields) == "unauthorized"
    assert library_requests(silo) == []


@pytest.mark.parametrize("command", list(COMMANDS))
async def test_a_profile_with_a_pin(
    hass: HomeAssistant,
    silo: FakeSilo,
    family: dict[str, Any],
    user_key: str,
    hass_ws_client: Any,
    command: str,
) -> None:
    """Is not shown, whether it is named or the one in the options."""
    paolo = profile_of(silo, family, "Paolo")
    paolo["has_pin"] = True
    await setup_entry(hass, make_entry(silo, user_key, options={"profile_id": paolo["id"]}))
    client = await hass_ws_client(hass)
    silo.clear_requests()
    for profile in ({"profile": "Paolo"}, {}):
        answer = await ask(client, command, LIBRARY, **profile, **COMMANDS[command])
        assert answer["error"] == samples.read("error")
    assert library_requests(silo) == []


async def test_a_user_who_may_only_read(
    hass: HomeAssistant,
    silo: FakeSilo,
    user_key: str,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    """Sees the library and cannot change it."""
    await setup_entry(hass, make_entry(silo, user_key))
    client = await hass_ws_client(hass, hass_read_only_access_token)
    assert (await ask_well(client, "overview", LIBRARY))["can_write"] is False
    fields = {"content_id": samples.MOVIE, "watched": True}
    assert await refusal(client, "set_state", LIBRARY, **fields) == "unauthorized"
    assert silo.watched == set()


async def test_the_rights_to_the_player_count_as_well(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    clock: Clock,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_client: Any,
) -> None:
    """Whoever is kept from a profile's player does not get in by the library entity."""
    ines = silo.add_profile("Ines")
    entry = await setup_entry(hass, make_entry(silo, live_key))
    client = await hass_ws_client(hass, hass_read_only_access_token)
    mine = player(hass, entry, silo)

    def allow(**entities: Any) -> None:
        hass_read_only_user.mock_policy({"entities": {"entity_ids": entities}})

    allow(**{LIBRARY: True, mine: True})
    number = await subscribe(client, LIBRARY)
    assert (await ask_well(client, "overview", LIBRARY))["can_write"] is True
    choices = await ask_well(client, "profiles", LIBRARY)
    assert [row["name"] for row in choices["profiles"]] == [owner_profile(silo)["name"]]
    for command, fields in COMMANDS.items():
        code = await refusal(client, command, LIBRARY, profile="Ines", **fields)
        assert code == "unauthorized", command

    # A picture says no more than the lists do.
    browser = await hass_client(hass_read_only_access_token)
    path = f"/api/ha_silo/image/{entry.entry_id}/{{}}/{samples.MOVIE}/poster/500?v={'0' * 12}"
    assert (await browser.get(path.format(owner_profile(silo)["id"]))).status == 200
    assert (await browser.get(path.format(ines["id"]))).status == 404

    allow(**{LIBRARY: True, mine: {"read": True}})
    assert (await ask_well(client, "overview", LIBRARY))["can_write"] is False
    fields = {"content_id": samples.MOVIE, "favorite": True}
    assert await refusal(client, "set_state", LIBRARY, **fields) == "unauthorized"

    # Taken away while the card is open, the messages stop.
    hub, profile_id = entry.runtime_data.hub, owner_profile(silo)["id"]
    await hub.set_favorite(profile_id, samples.MOVIE, True)
    assert await reason(client, number) == "progress"
    await clock.advance(QUIET_TIME)
    allow(**{LIBRARY: True})
    await hub.set_favorite(profile_id, samples.MOVIE, False)
    await nothing_waits(client)


async def test_a_library_entity_that_stands_for_nothing(
    hass: HomeAssistant, silo: FakeSilo, user_key: str, hass_ws_client: Any
) -> None:
    """Disabled, of an unloaded server, or left over from another key."""
    entry = await setup_entry(hass, make_entry(silo, user_key))
    client = await hass_ws_client(hass)
    registry = er.async_get(hass)
    registry.async_update_entity(LIBRARY, disabled_by=er.RegistryEntryDisabler.USER)
    assert await refusal(client, "overview", LIBRARY) == "not_found"
    registry.async_update_entity(LIBRARY, disabled_by=None)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await refusal(client, "overview", LIBRARY) == "not_found"

    monitoring = silo.add_key(scopes=("admin:monitor:read",))
    data = {**entry.data, "api_key": monitoring}
    hass.config_entries.async_update_entry(entry, data=data, options={})
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert registry.async_get(LIBRARY) is not None
    for command in ("overview", "profiles"):
        assert await refusal(client, command, LIBRARY) == "not_supported"


# -------------------------------------------------------------------- pictures


async def test_a_picture_without_a_player(
    hass: HomeAssistant,
    silo: FakeSilo,
    user_key: str,
    hass_ws_client: Any,
    hass_client_no_auth: Any,
) -> None:
    """The address a list gives works, for as long as the library entity stands."""
    await setup_entry(hass, make_entry(silo, user_key))
    client = await hass_ws_client(hass)
    answer = await ask_well(client, "item", LIBRARY, content_id=samples.MOVIE)
    address = answer["item"]["images"]["poster"]
    browser = await hass_client_no_auth()
    response = await browser.get(address)
    assert (response.status, await response.read()) == (200, b"one")
    er.async_get(hass).async_update_entity(LIBRARY, disabled_by=er.RegistryEntryDisabler.USER)
    assert (await browser.get(address)).status == 404


async def test_a_login_needs_the_right_to_the_library_entity(
    hass: HomeAssistant,
    silo: FakeSilo,
    family: dict[str, Any],
    user_key: str,
    hass_client: Any,
    hass_admin_user: Any,
) -> None:
    """Where there is no player, that is the right that counts."""
    entry = await setup_entry(hass, make_entry(silo, user_key))
    profile_id = profile_of(silo, family, "Paolo")["id"]
    base = f"/api/ha_silo/image/{entry.entry_id}/{profile_id}"
    address = f"{base}/{samples.MOVIE}/poster/500?v={'0' * 12}"
    browser = await hass_client()
    assert (await browser.get(address)).status == 200
    assert (await browser.get(address.replace(profile_id, "somebody"))).status == 404
    hass_admin_user.groups = []
    assert (await browser.get(address)).status == 404


def unload_during(
    hass: HomeAssistant, entry: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unload an entry in the moment in which its server is asked for the profiles."""
    reader = entry.runtime_data.reader
    released = reader.released

    async def slowly(options: Any) -> set[str]:
        found = await released(options)
        assert await hass.config_entries.async_unload(entry.entry_id)
        return found

    monkeypatch.setattr(reader, "released", slowly)


async def test_a_server_that_goes_while_it_is_asked(
    hass: HomeAssistant,
    silo: FakeSilo,
    user_key: str,
    hass_ws_client: Any,
    hass_client_no_auth: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A reload can fall into any wait. Nothing fails, and nothing is left behind."""
    entry = await setup_entry(hass, make_entry(silo, user_key))
    client = await hass_ws_client(hass)
    answer = await ask_well(client, "item", LIBRARY, content_id=samples.MOVIE)
    browser = await hass_client_no_auth()
    for command in (*COMMANDS, "picture"):
        unload_during(hass, entry, monkeypatch)
        if command == "picture":
            assert (await browser.get(answer["item"]["images"]["poster"])).status == 404
        else:
            assert await refusal(client, command, LIBRARY, **COMMANDS[command]) == "not_found"
        assert entry.state is ConfigEntryState.NOT_LOADED
        assert ha_silo_timers(hass) == []
        assert await hass.config_entries.async_setup(entry.entry_id)


# ---------------------------------------------------------------- subscriptions


def watcher_timers(hass: HomeAssistant) -> list[str]:
    """Timers of subscriptions, whatever they wait for."""
    return [name for name in ha_silo_timers(hass) if name.startswith(WATCHER_TIMER)]


async def test_an_open_card_looks_again_when_nobody_reports_playback(
    hass: HomeAssistant,
    silo: FakeSilo,
    family: dict[str, Any],
    clock: Clock,
    hass_ws_client: Any,
) -> None:
    """What somebody watched meanwhile is found, a few minutes later."""
    # Without scopes there is no events socket, whose timers would run as well.
    await setup_entry(hass, make_entry(silo, silo.add_key(user=family)))
    client = await hass_ws_client(hass)
    number = await subscribe(client, LIBRARY)
    for _ in range(2):
        assert len(watcher_timers(hass)) == 1
        await clock.advance(LOOK_AGAIN)
        assert await reason(client, number) == "progress"
        await clock.advance(QUIET_TIME)
        await nothing_waits(client)
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": number})
    assert (await client.receive_json())["success"]
    assert watcher_timers(hass) == []


async def test_no_card_looks_again_where_playback_is_seen(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """The end of a stream is heard of at once."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    client = await hass_ws_client(hass)
    for entity_id in (LIBRARY, player(hass, entry, silo)):
        await subscribe(client, entity_id)
    assert watcher_timers(hass) == []
