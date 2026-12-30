"""The library card's commands: who may ask, what is answered, and in which words."""

from __future__ import annotations

import json
from typing import Any

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import pytest

from custom_components.ha_silo.diagnostics import async_get_config_entry_diagnostics
from custom_components.ha_silo.library_watch import QUIET_TIME
from custom_components.ha_silo.players import profile_unique_id
from tests.core import library_samples as samples
from tests.fake_silo import FakeSilo, RecordedRequest
from tests.ha.conftest import (
    DOMAIN,
    Clock,
    MockConfigEntry,
    choice,
    connect,
    ha_silo_timers,
    make_entry,
    poll,
    settle,
    setup_entry,
    wait_for,
)

COMMANDS: dict[str, dict[str, Any]] = {
    "overview": {},
    "items": {"source": "library"},
    "item": {"content_id": samples.MOVIE},
    "episodes": {"series_id": samples.SERIES, "season_number": 1},
    "set_state": {"content_id": samples.MOVIE, "watched": True},
    "subscribe": {},
}
WATCHER_TIMER = "ha_silo library subscription"


@pytest.fixture(autouse=True)
async def web_server(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The commands are registered where Home Assistant has a web server."""
    samples.fill(silo)
    assert await async_setup_component(hass, "http", {})


def owner_profile(silo: FakeSilo) -> dict[str, Any]:
    """The profile every fake server starts with."""
    return silo.profiles[silo.owner["id"]][0]


def player(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    silo: FakeSilo,
    profile: Any = None,
    user: Any = None,
) -> str:
    """Entity id of a profile's media player."""
    key = ((user or silo.owner)["id"], (profile or owner_profile(silo))["id"])
    unique_id = profile_unique_id(entry, key, Platform.MEDIA_PLAYER)
    entity_id = er.async_get(hass).async_get_entity_id("media_player", DOMAIN, unique_id)
    assert entity_id is not None
    return entity_id


def library_requests(silo: FakeSilo) -> list[RecordedRequest]:
    """What was asked of the library. The events socket goes about its own business."""
    routes = ("/catalog", "/home", "/library", "/user/libraries", "/artwork", "/watched")
    return [row for row in silo.requests if row.path.startswith((*routes, "/favorites"))]


async def ask(client: Any, command: str, entity_id: str, **fields: Any) -> dict[str, Any]:
    """Send a command and return the whole answer."""
    message = {"type": f"ha_silo/library/{command}", "entity_id": entity_id, **fields}
    await client.send_json_auto_id(message)
    return await client.receive_json()


async def ask_well(client: Any, command: str, entity_id: str, **fields: Any) -> Any:
    """Send a command that works and return its result."""
    answer = await ask(client, command, entity_id, **fields)
    assert answer["success"], answer
    return answer["result"]


async def refusal(client: Any, command: str, entity_id: str, **fields: Any) -> str:
    """Send a command that fails and return the code of its error."""
    answer = await ask(client, command, entity_id, **fields)
    assert not answer["success"], answer
    return answer["error"]["code"]


# --------------------------------------------------------------------- answers


async def test_the_answers_are_the_samples(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """What the card's author was given is what the card gets."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    entity_id = player(hass, entry, silo)
    client = await hass_ws_client(hass)

    def neutral(answer: Any) -> Any:
        return samples.neutral(
            answer,
            server=silo.url,
            entry_id=entry.entry_id,
            profile_id=owner_profile(silo)["id"],
        )

    for name, request in samples.REQUESTS.items():
        fields = {key: value for key, value in request.items() if key != "command"}
        answer = await ask_well(client, request["command"], entity_id, **fields)
        assert neutral(answer) == samples.read(name), name
    assert await ask_well(client, "overview", entity_id) == samples.read("overview")


async def test_no_answer_leads_to_the_server(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """No address, no link of Silo's and no key, in answers and in errors."""
    options = {"public_url": "https://silo.example"}
    entry = await setup_entry(hass, make_entry(silo, live_key, options=options))
    entity_id = player(hass, entry, silo)
    client = await hass_ws_client(hass)
    answers = [await ask(client, name, entity_id, **more) for name, more in COMMANDS.items()]
    assert all(answer["success"] for answer in answers)
    silo.fail("/catalog*", 500, detail=f"failed at {silo.url}/api/v2/artwork?sig=abc {live_key}")
    failed = [
        await ask(client, name, entity_id, **COMMANDS[name])
        for name in ("items", "item", "episodes")
    ]
    assert {answer["error"]["code"] for answer in failed} == {"unknown_error"}
    silo.clear_faults()
    silo.drop("/catalog*")
    failed.append(await ask(client, "items", entity_id, source="library"))
    text = json.dumps([answers, failed]).replace("authSig=", "")
    assert "https://silo.example/item/" in text
    for word in (silo.url, "127.0.0.1", "/api/v2", "sig=", live_key):
        assert word not in text


async def test_the_page_in_silo_uses_the_servers_address_unless_told_otherwise(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """The one place where it is meant to be seen: a person opens it."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    client = await hass_ws_client(hass)
    answer = await ask_well(client, "item", player(hass, entry, silo), content_id=samples.MOVIE)
    assert answer["item"].pop("open_url") == f"{silo.url}/item/{samples.MOVIE}"
    assert silo.url not in json.dumps(answer)


# ------------------------------------------------------------------ who may ask


@pytest.mark.parametrize("command", list(COMMANDS))
async def test_a_user_without_the_right_to_read_the_player(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    hass_ws_client: Any,
    hass_admin_user: Any,
    command: str,
) -> None:
    """Learns nothing, not even which players exist, and Silo is not asked."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    entity_id = player(hass, entry, silo)
    hass_admin_user.groups = []
    client = await hass_ws_client(hass)
    silo.clear_requests()
    assert await refusal(client, command, entity_id, **COMMANDS[command]) == "unauthorized"
    unknown = "media_player.nobody"
    assert await refusal(client, command, unknown, **COMMANDS[command]) == "unauthorized"
    assert library_requests(silo) == []


async def test_a_user_who_may_only_read(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    """Sees the library and cannot change it."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    entity_id = player(hass, entry, silo)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    assert (await ask_well(client, "overview", entity_id))["can_write"] is False
    assert (await ask_well(client, "items", entity_id, source="library"))["items"]
    fields = {"content_id": samples.MOVIE, "watched": True}
    assert await refusal(client, "set_state", entity_id, **fields) == "unauthorized"
    assert silo.watched == set()


@pytest.mark.parametrize("command", list(COMMANDS))
async def test_profiles_that_are_not_released(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any, command: str
) -> None:
    """A PIN keeps a profile from dashboards until somebody chooses it."""
    private = silo.add_profile("Ines", has_pin=True)
    entry = await setup_entry(hass, make_entry(silo, live_key))
    client = await hass_ws_client(hass)
    entity_id = player(hass, entry, silo, private)
    silo.clear_requests()
    answer = await ask(client, command, entity_id, **COMMANDS[command])
    assert answer["error"] == samples.read("error")
    assert library_requests(silo) == []


async def test_the_choice_of_released_profiles(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """Exactly the chosen ones, with a PIN or without."""
    private = silo.add_profile("Ines", has_pin=True)
    options = choice(silo.owner, private["id"], with_pin=[private["id"]])
    entry = await setup_entry(hass, make_entry(silo, live_key, options=options))
    client = await hass_ws_client(hass)
    chosen = await ask_well(client, "overview", player(hass, entry, silo, private))
    assert chosen["profile"] == {"name": "Ines"}
    assert library_requests(silo)[-1].profile_id == private["id"]
    assert await refusal(client, "overview", player(hass, entry, silo)) == "unauthorized"


@pytest.mark.parametrize("chosen", [False, True])
async def test_a_pin_set_later_closes_the_profile(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    clock: Clock,
    hass_ws_client: Any,
    chosen: bool,
) -> None:
    """Without a reload, within ten minutes, also when somebody had chosen it."""
    options = choice(silo.owner, owner_profile(silo)["id"]) if chosen else {}
    entry = await setup_entry(hass, make_entry(silo, live_key, options=options))
    entity_id = player(hass, entry, silo)
    client = await hass_ws_client(hass)
    owner_profile(silo)["has_pin"] = True
    clock.move(601)
    assert await refusal(client, "items", entity_id, source="library") == "unauthorized"


async def test_a_profile_of_another_account(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, hass_ws_client: Any
) -> None:
    """An administrator's key knows its player, but the catalog refuses it."""
    other = silo.add_user("ines", profiles=("Ines",))
    profile = silo.profiles[other["id"]][0]
    options = choice(silo.owner, profile["id"])
    entry = await setup_entry(hass, make_entry(silo, admin_key, options=options))
    client = await hass_ws_client(hass)
    entity_id = player(hass, entry, silo, profile, other)
    for command, fields in COMMANDS.items():
        assert await refusal(client, command, entity_id, **fields) == "not_supported", command


async def test_a_key_that_cannot_browse(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any
) -> None:
    """A monitoring key knows who plays, and nothing of the catalog."""
    key = silo.add_key(scopes=("admin:monitor:read",))
    entry = await setup_entry(hass, make_entry(silo, key))
    client = await hass_ws_client(hass)
    assert await refusal(client, "overview", player(hass, entry, silo)) == "not_supported"


async def test_entities_that_give_no_access(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """Other integrations, other entities of ours, devices and unloaded servers."""
    silo.add_device("Projector", device_id="dev-1")
    entry = await setup_entry(hass, make_entry(silo, live_key))
    registry = er.async_get(hass)
    foreign = registry.async_get_or_create("media_player", "other", "x").entity_id
    # Somebody else's entity with our profile's unique id is not ours.
    unique_id = profile_unique_id(
        entry, (silo.owner["id"], owner_profile(silo)["id"]), Platform.MEDIA_PLAYER
    )
    double = registry.async_get_or_create("media_player", "other", unique_id).entity_id
    mine = {
        entity.entity_id for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    others = mine - {player(hass, entry, silo), "event.ha_silo_library"}
    assert len(others) == len(mine) - 2
    client = await hass_ws_client(hass)
    for entity_id in ("media_player.nobody", foreign, double, *others):
        assert await refusal(client, "overview", entity_id) == "not_found", entity_id

    entity_id = player(hass, entry, silo)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await refusal(client, "overview", entity_id) == "not_found"


# ----------------------------------------------------------- arguments and errors


@pytest.mark.parametrize(
    ("command", "fields"),
    [
        ("items", {}),
        ("items", {"source": "everything"}),
        ("items", {"source": "search"}),
        ("items", {"source": "search", "query": "   "}),
        ("items", {"source": "search", "query": "x" * 201}),
        ("items", {"source": "library", "limit": 0}),
        ("items", {"source": "library", "limit": 101}),
        ("items", {"source": "library", "filter": "some"}),
        ("items", {"source": "library", "sort": "-added_at"}),
        ("items", {"source": "library", "media_type": "audiobook"}),
        ("items", {"source": "library", "library_id": "../1"}),
        ("items", {"source": "library", "image_width": 0}),
        ("items", {"source": "library", "cursor": "made up"}),
        ("items", {"source": "library", "url": "http://silo.local"}),
        ("item", {}),
        ("item", {"content_id": ".."}),
        ("item", {"content_id": "a/b"}),
        ("item", {"content_id": "a\n"}),
        ("item", {"content_id": "x" * 201}),
        ("episodes", {"series_id": samples.SERIES}),
        ("episodes", {"series_id": samples.SERIES, "season_number": -1}),
        ("episodes", {"series_id": "..", "season_number": 1}),
        ("set_state", {"content_id": samples.MOVIE}),
        ("set_state", {"content_id": samples.MOVIE, "watched": "yes"}),
        ("set_state", {"content_id": "..", "favorite": True}),
    ],
)
async def test_arguments_that_make_no_sense(
    hass: HomeAssistant,
    silo: FakeSilo,
    live_key: str,
    hass_ws_client: Any,
    command: str,
    fields: dict[str, Any],
) -> None:
    """Are refused before Silo hears of them."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    client = await hass_ws_client(hass)
    silo.clear_requests()
    assert await refusal(client, command, player(hass, entry, silo), **fields) == "invalid_format"
    assert library_requests(silo) == []


async def test_what_silo_refuses(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """Each refusal has its code."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    entity_id = player(hass, entry, silo)
    client = await hass_ws_client(hass)
    assert await refusal(client, "item", entity_id, content_id="gone") == "not_in_silo"
    fields = {"series_id": samples.SERIES, "season_number": 9}
    assert await refusal(client, "episodes", entity_id, **fields) == "not_in_silo"
    for status, code in ((403, "not_supported"), (422, "invalid_format"), (500, "unknown_error")):
        silo.fail("/catalog", status, times=1)
        assert await refusal(client, "items", entity_id, source="library") == code
    # A library that the profile may not open. The card's own entity is right.
    silo.fail("/library/9/layout", 404, times=1)
    fields = {"source": "next_up", "library_id": "9"}
    assert await refusal(client, "items", entity_id, **fields) == "not_in_silo"


async def test_pages_follow_each_other(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """The cursor of one answer leads to the next, for the same list only."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    entity_id = player(hass, entry, silo)
    client = await hass_ws_client(hass)
    seen: list[str] = []
    fields: dict[str, Any] = {"source": "library", "sort": "title", "limit": 3}
    page = await ask_well(client, "items", entity_id, **fields)
    first = page["next_cursor"]
    while True:
        seen += [item["title"] for item in page["items"]]
        if page["next_cursor"] is None:
            break
        page = await ask_well(client, "items", entity_id, **fields, cursor=page["next_cursor"])
    assert seen == ["Granite Tide", "Paper Lighthouses", "Quiet Orchard", "Untitled Reel"]
    other = {**fields, "sort": "year", "cursor": first}
    assert await refusal(client, "items", entity_id, **other) == "invalid_format"


# ---------------------------------------------------------------------- writing


async def test_marking_a_title(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """As the profile of the player, one or both at once, and back."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    entity_id = player(hass, entry, silo)
    client = await hass_ws_client(hass)
    who = (silo.owner["id"], owner_profile(silo)["id"], samples.SERIES)
    fields = {"content_id": samples.SERIES, "watched": True, "favorite": True}
    assert await ask_well(client, "set_state", entity_id, **fields) == {}
    assert who in silo.watched
    assert who in silo.favorites
    fields = {"content_id": samples.SERIES, "favorite": False}
    assert await ask_well(client, "set_state", entity_id, **fields) == {}
    assert who in silo.watched
    assert who not in silo.favorites
    fields = {"content_id": "gone", "watched": True}
    assert await refusal(client, "set_state", entity_id, **fields) == "not_in_silo"


async def test_a_key_that_may_only_read(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any
) -> None:
    """The card is told beforehand, and a command by hand is refused."""
    key = silo.add_key(scopes=("admin:monitor:read", "catalog:read"))
    entry = await setup_entry(hass, make_entry(silo, key))
    entity_id = player(hass, entry, silo)
    client = await hass_ws_client(hass)
    assert (await ask_well(client, "overview", entity_id))["can_write"] is False
    fields = {"content_id": samples.MOVIE, "watched": True}
    assert await refusal(client, "set_state", entity_id, **fields) == "not_supported"
    assert silo.watched == set()


async def test_a_key_that_may_write_for_another_profile_only(
    hass: HomeAssistant, silo: FakeSilo, hass_ws_client: Any
) -> None:
    """The buttons are offered where they work, not wherever any key can write."""
    other = silo.add_profile("Ines")
    reader = silo.add_key(scopes=("admin:monitor:read", "catalog:read"))
    writer = silo.add_key(scopes=("catalog:read", "watch:write"), profile=other)
    entry = await setup_entry(hass, make_entry(silo, reader, writer))
    client = await hass_ws_client(hass)
    fields = {"content_id": samples.MOVIE, "watched": True}

    entity_id = player(hass, entry, silo)
    assert (await ask_well(client, "overview", entity_id))["can_write"] is False
    assert await refusal(client, "set_state", entity_id, **fields) == "not_supported"
    assert silo.watched == set()

    entity_id = player(hass, entry, silo, other)
    assert (await ask_well(client, "overview", entity_id))["can_write"] is True
    assert await ask_well(client, "set_state", entity_id, **fields) == {}
    assert silo.watched == {(silo.owner["id"], other["id"], samples.MOVIE)}


# ---------------------------------------------------------------- subscriptions


async def subscribe(client: Any, entity_id: str) -> int:
    """Subscribe and return the number its messages carry."""
    answer = await ask(client, "subscribe", entity_id)
    assert answer["success"], answer
    return answer["id"]


async def reason(client: Any, number: int) -> str:
    """Wait for the next message of a subscription."""
    message = await client.receive_json()
    assert (message["id"], message["type"]) == (number, "event"), message
    assert message["event"].keys() == {"reason"}
    return message["event"]["reason"]


async def nothing_waits(client: Any) -> None:
    """The next message is the answer to something asked now."""
    await client.send_json_auto_id({"type": "ping"})
    assert (await client.receive_json())["type"] == "pong"


async def test_the_three_causes(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock, hass_ws_client: Any
) -> None:
    """The catalog, a written state, and playback that ends."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    client = await hass_ws_client(hass)
    number = await subscribe(client, player(hass, entry, silo))
    await poll(hass, entry, "library")
    await poll(hass, entry)
    await nothing_waits(client)

    silo.add_item("Newcomer", library="1")
    await poll(hass, entry, "library")
    assert await reason(client, number) == "catalog"
    await clock.advance(QUIET_TIME)
    await clock.advance(QUIET_TIME)

    hub = entry.runtime_data.hub
    await hub.set_favorite(owner_profile(silo)["id"], samples.MOVIE, True)
    message = await reason(client, number)
    # A catalog message may still have been waiting; the written state follows.
    if message == "catalog":
        await clock.advance(QUIET_TIME)
        message = await reason(client, number)
    assert message == "progress"
    await clock.advance(QUIET_TIME)

    session = silo.add_session(media_item_id=samples.MOVIE)
    await poll(hass, entry)
    await nothing_waits(client)
    silo.end_session(session["session_id"])
    silo.add_history(session)
    await poll(hass, entry)
    assert await reason(client, number) == "progress"


async def test_what_other_profiles_do_is_not_told(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """Neither their playback nor what they mark."""
    other = silo.add_profile("Ines")
    entry = await setup_entry(hass, make_entry(silo, live_key))
    client = await hass_ws_client(hass)
    await subscribe(client, player(hass, entry, silo))
    session = silo.add_session(profile=other, media_item_id=samples.MOVIE)
    await poll(hass, entry)
    silo.end_session(session["session_id"])
    silo.add_history(session)
    await poll(hass, entry)
    await entry.runtime_data.hub.set_watched(other["id"], samples.MOVIE, True)
    await nothing_waits(client)


async def test_messages_keep_their_distance(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, clock: Clock, hass_ws_client: Any
) -> None:
    """One at once, and one for everything that happens in the next two seconds."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    client = await hass_ws_client(hass)
    number = await subscribe(client, player(hass, entry, silo))
    hub, profile_id = entry.runtime_data.hub, owner_profile(silo)["id"]
    for _ in range(4):
        await hub.set_watched(profile_id, samples.MOVIE, True)
    assert await reason(client, number) == "progress"
    await nothing_waits(client)
    await clock.advance(QUIET_TIME)
    assert await reason(client, number) == "progress"
    await clock.advance(QUIET_TIME)
    await nothing_waits(client)
    assert WATCHER_TIMER not in ha_silo_timers(hass)


async def test_nothing_is_left_of_a_subscription(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """Whether the card, the connection or the entry goes first."""
    entry = await connect(hass, silo, make_entry(silo, live_key))
    entity_id = player(hass, entry, silo)
    runtime = entry.runtime_data
    profile_id = owner_profile(silo)["id"]

    client = await hass_ws_client(hass)
    number = await subscribe(client, entity_id)
    await subscribe(client, entity_id)
    assert len(runtime.watchers) == 2
    await runtime.hub.set_watched(profile_id, samples.MOVIE, True)
    assert WATCHER_TIMER in ha_silo_timers(hass)
    for _ in range(2):
        await client.receive_json()
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": number})
    assert (await client.receive_json())["success"]
    assert len(runtime.watchers) == 1
    await client.close()
    await wait_for(lambda: not runtime.watchers, "the connection to be forgotten")
    assert WATCHER_TIMER not in ha_silo_timers(hass)

    client = await hass_ws_client(hass)
    await subscribe(client, entity_id)
    await runtime.hub.set_watched(profile_id, samples.MOVIE, False)
    await client.receive_json()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await settle(hass)
    assert not runtime.watchers
    assert ha_silo_timers(hass) == []
    await client.close()
    await hass.async_block_till_done()


async def test_a_refused_subscription_leaves_nothing(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """There is nothing to end afterwards."""
    private = silo.add_profile("Ines", has_pin=True)
    entry = await setup_entry(hass, make_entry(silo, live_key))
    client = await hass_ws_client(hass)
    assert await refusal(client, "subscribe", player(hass, entry, silo, private)) == "unauthorized"
    assert not entry.runtime_data.watchers


# ------------------------------------------------------------------------ setup


async def test_commands_outlive_a_reload(
    hass: HomeAssistant, silo: FakeSilo, live_key: str, hass_ws_client: Any
) -> None:
    """They are registered once and find the entry as it is now."""
    entry = await setup_entry(hass, make_entry(silo, live_key))
    entity_id = player(hass, entry, silo)
    client = await hass_ws_client(hass)
    assert (await ask_well(client, "items", entity_id, source="library"))["items"]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert (await ask_well(client, "items", entity_id, source="library"))["items"]


async def test_the_new_options_stay_out_of_the_diagnostics(
    hass: HomeAssistant, silo: FakeSilo, live_key: str
) -> None:
    """One names people's profiles, the other an address."""
    profile_id = owner_profile(silo)["id"]
    options = choice(silo.owner, profile_id, with_pin=[profile_id])
    options["public_url"] = "https://silo.example"
    entry = await setup_entry(hass, make_entry(silo, live_key, options=options))
    text = json.dumps(await async_get_config_entry_diagnostics(hass, entry), default=str)
    assert profile_id not in text
    assert "silo.example" not in text
