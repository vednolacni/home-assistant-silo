"""The actions that address a server: scans, metadata, watch state and the catalog."""

from __future__ import annotations

from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
    UnknownUser,
)
import pytest
import voluptuous as vol

from tests.fake_silo import MONITOR_SCOPES, FakeSilo
from tests.ha.conftest import DOMAIN, MockConfigEntry, choice, make_entry, settle, setup_entry


async def act(
    hass: HomeAssistant, service: str, context: Context | None = None, **data: Any
) -> None:
    """Call an action without asking for a response."""
    await hass.services.async_call(DOMAIN, service, data, blocking=True, context=context)


async def ask(
    hass: HomeAssistant, service: str, context: Context | None = None, **data: Any
) -> Any:
    """Call an action and return its response."""
    return await hass.services.async_call(
        DOMAIN, service, data, blocking=True, context=context, return_response=True
    )


async def with_libraries(hass: HomeAssistant, silo: FakeSilo, key: str) -> MockConfigEntry:
    """An entry of a server with two libraries that are switched on, and one that is not."""
    silo.add_library("Movies", library_id="1")
    silo.add_library("TV Shows", kind="series", library_id="2")
    silo.add_library("Attic", library_id="3", enabled=False)
    return await setup_entry(hass, make_entry(silo, key))


# ------------------------------------------------------------------- libraries


async def test_scan_every_library(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """The response names each scan that was started."""
    await with_libraries(hass, silo, admin_key)

    response = await ask(hass, "scan_library")

    assert response == {
        "scans": [
            {
                "library_id": "1",
                "name": "Movies",
                "type": "movies",
                "mode": "library",
                "status": "accepted",
            },
            {
                "library_id": "2",
                "name": "TV Shows",
                "type": "series",
                "mode": "library",
                "status": "accepted",
            },
        ]
    }
    assert silo.scans == [{"library_id": "1"}, {"library_id": "2"}]


@pytest.mark.parametrize(
    ("data", "scanned"),
    [
        ({"library_id": "2"}, "2"),
        ({"library_id": "movies"}, "1"),
        ({"library_type": "TV shows"}, "2"),
        # A library that is missing from the list: the server knows better.
        ({"library_id": "3"}, "3"),
    ],
)
async def test_scan_one_library(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, data: dict[str, str], scanned: str
) -> None:
    """A library is named by its id, its name or its type; a response is optional."""
    await with_libraries(hass, silo, admin_key)

    await act(hass, "scan_library", **data)

    assert silo.scans == [{"library_id": scanned}]


@pytest.mark.parametrize(
    ("data", "key"),
    [
        ({"library_type": "podcasts"}, "no_matching_library"),
        ({"library_id": "1", "library_type": "series"}, "library_type_mismatch"),
        ({"library_id": "99"}, "library_not_found"),
    ],
)
async def test_a_library_that_does_not_fit(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, data: dict[str, str], key: str
) -> None:
    """Nothing is scanned when the call names no library there is."""
    await with_libraries(hass, silo, admin_key)

    with pytest.raises(HomeAssistantError) as err:
        await act(hass, "scan_library", **data)

    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == key
    assert not silo.scans


async def test_one_refused_library_does_not_stop_the_others(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The second library is scanned, and the error names the first."""
    await with_libraries(hass, silo, admin_key)
    silo.fail("/scan", 422, times=1)

    with pytest.raises(HomeAssistantError) as err:
        await act(hass, "scan_library")

    assert err.value.translation_key == "scan_failed"
    assert (err.value.translation_placeholders or {})["libraries"] == "Movies"
    assert silo.scans == [{"library_id": "2"}]


async def test_refresh_metadata(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """The server queues a job and the response identifies it."""
    await with_libraries(hass, silo, admin_key)

    response = await ask(hass, "refresh_metadata", library_id="2", mode="FULL")

    ((job_id, job),) = silo.jobs.items()
    assert (job["library_id"], job["mode"]) == ("2", "full")
    assert response == {
        "jobs": [
            {
                "library_id": "2",
                "name": "TV Shows",
                "type": "series",
                "job_id": job_id,
                "kind": "metadata_refresh",
                "state": "queued",
            }
        ]
    }

    await act(hass, "refresh_metadata", library_id="1")
    assert [job["mode"] for job in silo.jobs.values()] == ["full", "quick"]


@pytest.mark.parametrize("service", ["scan_library", "refresh_metadata"])
async def test_only_administrators_and_automations_put_the_server_to_work(
    hass: HomeAssistant,
    silo: FakeSilo,
    admin_key: str,
    hass_admin_user: Any,
    hass_read_only_user: Any,
    service: str,
) -> None:
    """Nobody else, whatever they may control in Home Assistant."""
    await with_libraries(hass, silo, admin_key)

    for user_id, refusal in ((hass_read_only_user.id, Unauthorized), ("nobody", UnknownUser)):
        with pytest.raises(refusal):
            await act(hass, service, Context(user_id=user_id), library_id="1")
        with pytest.raises(refusal):
            await ask(hass, service, Context(user_id=user_id), library_id="1")
    assert not silo.scans
    assert not silo.jobs

    # An automation has no user, and both get their response.
    for context in (Context(user_id=hass_admin_user.id), Context()):
        ((started,),) = (await ask(hass, service, context, library_id="1")).values()
        assert started["library_id"] == "1"
    assert len(silo.scans) + len(silo.jobs) == 2


# ----------------------------------------------------------------- watch state


@pytest.mark.parametrize(
    ("service", "field", "marks"),
    [("mark_watched", "watched", "watched"), ("set_favorite", "favorite", "favorites")],
)
async def test_mark_an_item_for_a_profile(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, service: str, field: str, marks: str
) -> None:
    """The entry's own profile is used unless another one is named."""
    kids = silo.add_profile("Kids")["id"]
    marta = silo.profiles[silo.owner["id"]][0]["id"]
    silo.add_item("Paper Harbor", content_id="m1")
    await setup_entry(hass, make_entry(silo, admin_key, options={"profile_id": marta}))
    found: set[tuple[str, str, str]] = getattr(silo, marks)

    await act(hass, service, content_id="m1")
    assert found == {(silo.owner["id"], marta, "m1")}

    await act(hass, service, content_id="m1", profile="kids")
    assert found == {(silo.owner["id"], marta, "m1"), (silo.owner["id"], kids, "m1")}

    await act(hass, service, content_id="m1", **{field: False})
    assert found == {(silo.owner["id"], kids, "m1")}


async def test_the_second_key_of_the_account_writes(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The first key browses, but only the second one may set the marks."""
    marta = silo.profiles[silo.owner["id"]][0]["id"]
    silo.add_item("Paper Harbor", content_id="m1")
    reader = silo.add_key(scopes=("catalog:read",))
    writer = silo.add_key(scopes=("watch:write",))
    await setup_entry(hass, make_entry(silo, reader, writer))

    await act(hass, "mark_watched", content_id="m1")

    assert silo.watched == {(silo.owner["id"], marta, "m1")}


async def test_a_profile_that_does_not_exist(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """A typing error must not mark the item for somebody else."""
    silo.add_item("Paper Harbor", content_id="m1")
    await setup_entry(hass, make_entry(silo, admin_key))

    with pytest.raises(ServiceValidationError) as err:
        await act(hass, "mark_watched", content_id="m1", profile="Nobody")

    assert err.value.translation_key == "unknown_profile"
    assert not silo.watched


@pytest.mark.parametrize(
    ("problem", "key"),
    [
        ("missing", "item_not_found"),
        ("unauthorized", "authentication_failed"),
        ("forbidden", "permission_denied"),
        ("throttled", "rate_limited"),
        ("broken", "server_error"),
        ("refused", "request_failed"),
        ("lost", "cannot_connect"),
    ],
)
async def test_errors_of_the_server_are_translated(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, problem: str, key: str
) -> None:
    """Each kind of failure has a message of its own."""
    silo.add_item("Paper Harbor", content_id="m1")
    await setup_entry(hass, make_entry(silo, admin_key))
    path = "/watched/*"
    if problem == "missing":
        silo.items.clear()
    elif problem == "throttled":
        silo.rate_limit(path, 60)
    elif problem == "lost":
        silo.drop(path)
    else:
        status = {"unauthorized": 401, "forbidden": 403, "broken": 500, "refused": 422}[problem]
        silo.fail(path, status)

    with pytest.raises(HomeAssistantError) as err:
        await act(hass, "mark_watched", content_id="m1")

    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == key


# --------------------------------------------------------------------- catalog


async def test_search(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """Items come as cards, with the number of all matches and how sure it is."""
    silo.add_library("Movies", library_id="1")
    silo.add_item("Paper Harbor", content_id="m1", library="1", year=2026)
    silo.add_item("Old Harbor", content_id="m2")
    silo.add_item("Harbor Lights", kind="series", content_id="s1")
    silo.add_item("Granite Tide", content_id="m3")
    await setup_entry(hass, make_entry(silo, admin_key))

    response = await ask(hass, "search", query="harbor", limit=2)
    assert len(response["items"]) == 2
    assert (response["total"], response["total_exact"]) == (3, True)

    response = await ask(hass, "search", query="harbor", media_type="movie", library_id="Movies")
    (item,) = response["items"]
    assert (item["content_id"], item["title"]) == ("m1", "Paper Harbor")
    assert (item["media_type"], item["year"]) == ("movie", 2026)

    response = await ask(hass, "search", query="nothing like it")
    assert response == {"items": [], "total": 0, "total_exact": True}


async def test_get_item(hass: HomeAssistant, silo: FakeSilo, admin_key: str) -> None:
    """One item with everything worth telling, and artwork as full addresses."""
    silo.add_item(
        "Paper Harbor",
        content_id="m1",
        overview="A lighthouse keeper writes letters. " * 40,
        ratings=[{"source": "tmdb", "name": "TMDB", "score": 7.9, "display": "7.9", "votes": 12}],
        cast=[{"name": "Ada Example", "character": "Keeper"}, {"character": "Nobody"}],
        poster_url="/api/v2/artwork/m1?sig=0",
    )
    await setup_entry(hass, make_entry(silo, admin_key))
    await act(hass, "set_favorite", content_id="m1")

    response = await ask(hass, "get_item", content_id="m1")

    assert response["content_id"] == "m1"
    assert response["title"] == "Paper Harbor"
    assert response["media_type"] == "movie"
    assert len(response["overview"]) > 1000
    assert response["ratings"] == [
        {"source": "tmdb", "name": "TMDB", "score": 7.9, "display": "7.9"}
    ]
    assert response["cast"] == ["Ada Example"]
    assert response["watched"] is False
    assert response["favorite"] is True
    assert response["artwork"] == {"poster": f"{silo.url}/api/v2/artwork/m1?sig=0"}


# --------------------------------------------------------- which user, which profile


@pytest.mark.parametrize(
    ("service", "call", "field"),
    [
        ("search", ask, "query"),
        ("get_item", ask, "content_id"),
        ("mark_watched", act, "content_id"),
        ("set_favorite", act, "content_id"),
    ],
)
async def test_a_user_gets_the_profiles_that_the_dashboards_show(
    hass: HomeAssistant,
    silo: FakeSilo,
    admin_key: str,
    hass_admin_user: Any,
    hass_read_only_user: Any,
    service: str,
    call: Any,
    field: str,
) -> None:
    """Administrators and what runs without a user get every profile of the account."""
    marta = silo.profiles[silo.owner["id"]][0]["id"]
    ines = silo.add_profile("Ines", has_pin=True)["id"]
    silo.add_item("Paper Harbor", content_id="m1")
    await setup_entry(hass, make_entry(silo, admin_key, options={"profile_id": marta}))
    # The requests are counted below, so nothing of the setup may be under way.
    await settle(hass)
    data = {field: "m1"}
    user = Context(user_id=hass_read_only_user.id)

    async def acted_as(context: Context | None, **profile: str) -> str | None:
        silo.clear_requests()
        await call(hass, service, context, **data, **profile)
        (sent,) = silo.requests
        assert sent.status is not None
        assert sent.status < 300
        return sent.profile_id

    # By its name or by its id, and a user nobody knows has no more rights.
    for context, profile in (
        (user, "Ines"),
        (user, ines),
        (Context(user_id="nobody"), "Ines"),
    ):
        silo.clear_requests()
        with pytest.raises(ServiceValidationError) as refused:
            await call(hass, service, context, **data, profile=profile)
        assert refused.value.translation_domain == DOMAIN
        assert refused.value.translation_key == "profile_not_released"
        assert refused.value.translation_placeholders == {"profile": "Ines"}
        assert silo.requests == []

    assert await acted_as(user) == marta
    assert await acted_as(user, profile="Marta") == marta
    assert await acted_as(Context(user_id=hass_admin_user.id), profile="Ines") == ines
    assert await acted_as(Context(), profile="Ines") == ines
    assert await acted_as(None, profile="Ines") == ines


async def test_the_own_profile_has_to_be_released_for_a_user_as_well(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, hass_read_only_user: Any
) -> None:
    """Nobody is released here, and the call names no profile."""
    await setup_entry(hass, make_entry(silo, admin_key, options=choice(silo.owner)))
    await settle(hass)
    silo.clear_requests()

    with pytest.raises(ServiceValidationError) as refused:
        await ask(hass, "search", Context(user_id=hass_read_only_user.id), query="harbor")

    assert refused.value.translation_placeholders == {"profile": "Marta"}
    assert silo.requests == []


# ------------------------------------------------------- which server, which key


async def test_the_server_has_to_be_named_when_there_are_two(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """With one server the field can be left out, with two it cannot."""
    async with FakeSilo() as other:
        other.identity["server_id"] = "silo-fake-other"
        silo.add_item("Here", content_id="m1")
        other.add_item("There", content_id="m1")
        await setup_entry(hass, make_entry(silo, admin_key, title="Home"))
        second = await setup_entry(
            hass, make_entry(other, other.add_key(), title="Cabin", server_id="silo-fake-other")
        )

        with pytest.raises(ServiceValidationError) as err:
            await ask(hass, "get_item", content_id="m1")
        assert err.value.translation_key == "multiple_entries"
        assert err.value.translation_placeholders == {"servers": "Cabin, Home"}

        response = await ask(hass, "get_item", content_id="m1", config_entry_id=second.entry_id)
        assert response["title"] == "There"

        assert await hass.config_entries.async_unload(second.entry_id)
        await hass.async_block_till_done()
        assert (await ask(hass, "get_item", content_id="m1"))["title"] == "Here"


async def test_actions_without_a_loaded_server(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str
) -> None:
    """The actions stay registered after an unload and say what is wrong."""
    entry = await setup_entry(hass, make_entry(silo, admin_key))
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError) as err:
        await ask(hass, "search", query="harbor")
    assert err.value.translation_key == "no_loaded_entry"
    with pytest.raises(ServiceValidationError):
        await ask(hass, "search", query="harbor", config_entry_id=entry.entry_id)


@pytest.mark.parametrize(
    ("service", "data", "key"),
    [
        ("scan_library", {}, "scan_unavailable"),
        ("refresh_metadata", {}, "libraries_unavailable"),
        ("mark_watched", {"content_id": "m1"}, "catalog_unavailable"),
    ],
)
async def test_actions_the_key_has_no_right_to(
    hass: HomeAssistant, silo: FakeSilo, service: str, data: dict[str, str], key: str
) -> None:
    """A missing right is named before anything is sent."""
    await setup_entry(hass, make_entry(silo, silo.add_key(scopes=MONITOR_SCOPES)))

    with pytest.raises(ServiceValidationError) as err:
        await act(hass, service, **data)

    assert err.value.translation_key == key


@pytest.mark.parametrize(
    ("service", "data"),
    [
        ("search", {}),
        ("search", {"query": "  "}),
        ("search", {"query": "harbor", "limit": 51}),
        ("search", {"query": "harbor", "media_type": "podcast"}),
        ("get_item", {}),
        ("refresh_metadata", {"mode": "slow"}),
        ("mark_watched", {"content_id": "m1", "surprise": 1}),
    ],
)
async def test_calls_that_the_schema_refuses(
    hass: HomeAssistant, silo: FakeSilo, admin_key: str, service: str, data: dict[str, Any]
) -> None:
    """Checked by Home Assistant before the integration sees the call."""
    await setup_entry(hass, make_entry(silo, admin_key))
    with_response = service in ("search", "get_item")

    with pytest.raises(vol.Invalid):
        await (ask if with_response else act)(hass, service, **data)
