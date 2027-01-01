"""Messages on the screens: the notify entities and the ``send_message`` action."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import async_get_platforms
import pytest

from tests.fake_silo import MONITOR, FakeSilo
from tests.ha.conftest import (
    DOMAIN,
    Clock,
    MockConfigEntry,
    entity_ids,
    make_entry,
    setup_entry,
    state_of,
)

ALL_SCREENS = "notify.ha_silo_all_screens"
PROFILE = "notify.ha_silo_marta"
DEVICE = "notify.ha_silo_living_room_tv"
PLAYER = "media_player.ha_silo_marta"
DEVICE_PLAYER = "media_player.ha_silo_living_room_tv"
#: Every message the fake is asked to show.
MESSAGES = "/admin/sessions/*/message"


async def loaded(hass: HomeAssistant, silo: FakeSilo) -> MockConfigEntry:
    """An entry that may send messages."""
    return await setup_entry(hass, make_entry(silo, silo.add_key()))


def watch(silo: FakeSilo, **fields: Any) -> dict[str, Any]:
    """Let the owner watch something on a television that has a name."""
    if not silo.devices:
        silo.add_device("Living room TV", device_id="tv-1")
    return silo.add_session(**{"device_id": "tv-1", **fields})


async def notify(hass: HomeAssistant, targets: str | list[str], message: str, **data: Any) -> None:
    """Send through Home Assistant's own action."""
    await hass.services.async_call(
        "notify",
        "send_message",
        {"entity_id": targets, "message": message, **data},
        blocking=True,
    )


async def send(hass: HomeAssistant, targets: str | list[str], message: str, **data: Any) -> Any:
    """Send through the integration's action and return the response per player."""
    return await hass.services.async_call(
        DOMAIN,
        "send_message",
        {"entity_id": targets, "message": message, **data},
        blocking=True,
        return_response=True,
    )


def shown(silo: FakeSilo) -> list[tuple[str, str, str | None]]:
    """Session, message and title of everything that reached a player."""
    return [
        (sent["session_id"], sent["message"], sent.get("title"))
        for sent in silo.commands
        if sent["action"] == "message"
    ]


# --------------------------------------------------------------- notify entities


@pytest.mark.parametrize("target", [ALL_SCREENS, PROFILE, DEVICE])
async def test_each_kind_of_target_shows_a_message(
    hass: HomeAssistant, silo: FakeSilo, target: str
) -> None:
    """All screens, one profile and one device reach the same session here."""
    row = watch(silo)
    await loaded(hass, silo)
    assert state_of(hass, target) == "unknown"

    await notify(hass, target, "Dinner is ready", title="Kitchen")

    assert shown(silo) == [(row["session_id"], "Dinner is ready", "Kitchen")]
    # The time of the last message is the state of a notify entity.
    assert state_of(hass, target) != "unknown"


@pytest.mark.parametrize("target", [ALL_SCREENS, PROFILE, DEVICE])
async def test_a_target_ignores_what_silo_cannot_show(
    hass: HomeAssistant, silo: FakeSilo, target: str
) -> None:
    """Home Assistant may hand over more than text and title from 2027.1 on."""
    row = watch(silo)
    await loaded(hass, silo)
    (entity,) = (
        platform.entities[target]
        for platform in async_get_platforms(hass, DOMAIN)
        if target in platform.entities
    )

    await entity.async_send_message("Dinner is ready", title="Kitchen", attachment="menu.jpg")

    assert shown(silo) == [(row["session_id"], "Dinner is ready", "Kitchen")]


async def test_a_message_needs_no_title(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The title stays out of the request when there is none."""
    row = watch(silo)
    await loaded(hass, silo)

    await notify(hass, PROFILE, "  Dinner is ready  ")

    assert shown(silo) == [(row["session_id"], "Dinner is ready", None)]
    assert "title" not in silo.requests_to(MESSAGES)[-1].body


async def test_all_screens_reaches_every_screen(hass: HomeAssistant, silo: FakeSilo) -> None:
    """A session without a live connection cannot show anything and is left out."""
    guest = silo.add_user("ines", profiles=("Ines",))
    first = watch(silo)
    second = silo.add_session(user=guest)
    silo.add_session(user=guest, has_playback_control=False)
    await loaded(hass, silo)

    await notify(hass, ALL_SCREENS, "Doorbell")

    assert {sent[0] for sent in shown(silo)} == {first["session_id"], second["session_id"]}
    assert len(silo.requests_to(MESSAGES)) == 2


async def test_all_screens_without_an_audience_is_quiet(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    """A doorbell automation must not fail because the television is off."""
    await loaded(hass, silo)

    await notify(hass, ALL_SCREENS, "Doorbell")

    assert not silo.requests_to(MESSAGES)


async def test_one_target_without_an_audience_is_an_error(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    """Whoever names one profile wants to know that nobody saw it."""
    await loaded(hass, silo)

    with pytest.raises(ServiceValidationError) as err:
        await notify(hass, PROFILE, "Dinner is ready")

    assert err.value.translation_key == "no_session"
    assert state_of(hass, PROFILE) == "unknown"


async def test_no_targets_without_the_right_to_send(hass: HomeAssistant, silo: FakeSilo) -> None:
    """A key that may only watch gets players, but nothing to send to."""
    watch(silo)
    entry = await setup_entry(hass, make_entry(silo, silo.add_key(scopes=(MONITOR,))))

    found = entity_ids(hass, entry)
    assert PLAYER in found
    assert not [entity_id for entity_id in found if entity_id.startswith("notify.")]
    with pytest.raises(ServiceValidationError) as err:
        await send(hass, PLAYER, "Hello")
    assert err.value.translation_key == "messages_unavailable"


# ------------------------------------------------------------------- duplicates


async def test_two_targets_with_one_screen_show_a_message_once(
    hass: HomeAssistant, silo: FakeSilo, clock: Clock
) -> None:
    """A profile and the device it plays on are often called together, as in an area."""
    row = watch(silo)
    await loaded(hass, silo)

    await notify(hass, [PROFILE, DEVICE, ALL_SCREENS], "Dinner is ready")
    assert shown(silo) == [(row["session_id"], "Dinner is ready", None)]

    # Another text is another message, and so is the same one a little later.
    await notify(hass, DEVICE, "Now")
    clock.move(3)
    await notify(hass, DEVICE, "Dinner is ready")
    assert [sent[1] for sent in shown(silo)] == ["Dinner is ready", "Now", "Dinner is ready"]


async def test_a_failed_message_can_be_repeated_at_once(
    hass: HomeAssistant, silo: FakeSilo
) -> None:
    """Only a message that arrived counts as a duplicate."""
    watch(silo)
    await loaded(hass, silo)
    silo.fail(MESSAGES, 403)
    with pytest.raises(HomeAssistantError):
        await notify(hass, PROFILE, "Dinner is ready")
    silo.clear_faults()

    await notify(hass, PROFILE, "Dinner is ready")

    assert len(shown(silo)) == 1


# ----------------------------------------------------------------------- errors


@pytest.mark.parametrize(
    ("fault", "key"),
    [
        ({"status": 409}, "no_live_control"),
        ({"status": 409, "headers": {"X-Silo-Latest-Sequence": "99"}}, "command_superseded"),
        ({"status": 404}, "session_gone"),
        ({"status": 403}, "control_denied"),
        ({"status": 500}, "command_failed"),
    ],
)
@pytest.mark.parametrize("target", [ALL_SCREENS, PROFILE])
async def test_a_refused_message_says_why(
    hass: HomeAssistant, silo: FakeSilo, target: str, fault: dict[str, Any], key: str
) -> None:
    """When no screen could be reached the action fails with the reason."""
    watch(silo)
    await loaded(hass, silo)
    silo.fail(MESSAGES, **fault)

    with pytest.raises(HomeAssistantError) as err:
        await notify(hass, target, "Dinner is ready")

    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == key
    assert state_of(hass, target) == "unknown"


async def test_one_screen_of_two_is_enough(hass: HomeAssistant, silo: FakeSilo) -> None:
    """A player that went away does not turn a delivered message into a failure."""
    first = watch(silo)
    second = silo.add_session()
    await loaded(hass, silo)
    silo.fail(f"/admin/sessions/{first['session_id']}/message", 409)

    await notify(hass, ALL_SCREENS, "Doorbell")

    assert [sent[0] for sent in shown(silo)] == [second["session_id"]]


@pytest.mark.parametrize(
    ("message", "title", "key"),
    [
        ("   ", None, "message_empty"),
        ("x" * 2049, None, "message_too_long"),
        ("Hello", "x" * 257, "title_too_long"),
    ],
)
async def test_texts_the_server_would_refuse(
    hass: HomeAssistant, silo: FakeSilo, message: str, title: str | None, key: str
) -> None:
    """Checked before anything is sent, by both ways of sending."""
    watch(silo)
    await loaded(hass, silo)
    data = {} if title is None else {"title": title}

    with pytest.raises(ServiceValidationError) as err:
        await notify(hass, PROFILE, message, **data)
    assert err.value.translation_key == key
    with pytest.raises(ServiceValidationError) as err:
        await send(hass, PLAYER, message, **data)
    assert err.value.translation_key == key
    assert not silo.requests_to(MESSAGES)


async def test_the_longest_texts_are_sent(hass: HomeAssistant, silo: FakeSilo) -> None:
    """The limits themselves are allowed."""
    watch(silo)
    await loaded(hass, silo)

    await notify(hass, PROFILE, "x" * 2048, title="y" * 256)

    ((_, message, title),) = shown(silo)
    assert (len(message), len(title or "")) == (2048, 256)


# ------------------------------------------------------------- the action's answer


async def test_the_action_tells_what_happened(hass: HomeAssistant, silo: FakeSilo) -> None:
    """Every player answers for itself, so an idle one hides nothing."""
    silo.add_profile("Kids")
    row = watch(silo)
    await loaded(hass, silo)

    response = await send(
        hass, [PLAYER, "media_player.ha_silo_kids"], "Dinner is ready", title="Kitchen"
    )

    assert response == {
        PLAYER: {"status": "sent", "sessions": 1, "accepted": 1, "acknowledged": 1},
        "media_player.ha_silo_kids": {
            "status": "no_session",
            "sessions": 0,
            "accepted": 0,
            "acknowledged": 0,
        },
    }
    assert shown(silo) == [(row["session_id"], "Dinner is ready", "Kitchen")]


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (409, "no_live_control"),
        (404, "session_gone"),
        (403, "control_denied"),
        (503, "command_failed"),
    ],
)
async def test_the_action_reports_a_failure_in_its_answer(
    hass: HomeAssistant, silo: FakeSilo, status: int, code: str
) -> None:
    """Whoever asks for the answer gets it instead of an error."""
    watch(silo)
    await loaded(hass, silo)
    silo.fail(MESSAGES, status)

    response = await send(hass, [PLAYER, DEVICE_PLAYER], "Dinner is ready")

    assert set(response) == {PLAYER, DEVICE_PLAYER}
    for answer in response.values():
        assert answer["status"] == "failed"
        assert answer["sessions"] == 1
        assert answer["accepted"] == 0
        assert isinstance(answer["error"], str)
        assert answer["error"]
        # The text may change; this is what the cards and scripts compare.
        assert answer["error_code"] == code


async def test_the_action_without_an_answer_raises(hass: HomeAssistant, silo: FakeSilo) -> None:
    """Without a response the failure has to show in another way."""
    entry = await loaded(hass, silo)

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "send_message", {"entity_id": PLAYER, "message": "Hello"}, blocking=True
        )
    assert err.value.translation_key == "no_session"

    watch(silo)
    await entry.runtime_data.sessions.async_refresh()
    silo.fail(MESSAGES, 404)
    with pytest.raises(HomeAssistantError) as failed:
        await hass.services.async_call(
            DOMAIN, "send_message", {"entity_id": PLAYER, "message": "Hello"}, blocking=True
        )
    assert failed.value.translation_key == "session_gone"
