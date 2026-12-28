"""Shared setup for the tests that run inside Home Assistant.

Two test packages supply the same fixtures: the official
``pytest-homeassistant`` (Home Assistant 2026.11 and newer) and the community
plugin it replaced, which the job for the oldest supported release still uses.
Import the helpers from here so a test works with either:

    from tests.ha.conftest import MockConfigEntry

``custom_components`` is imported here, before any fixture runs. The older
plugin later puts a package of the same name on the path, and the one imported
first is the one Home Assistant searches for integrations.

``aiohttp_client`` is imported here as well. pytest-aiohttp has a fixture of
the same name, and which of the two a test gets would depend on the order in
which pytest finds the plugins. A fixture in a conftest goes first. Home
Assistant's keeps the router open, as a running Home Assistant does, so an
integration can still be set up after a client has connected.

The integration talks to ``tests/fake_silo.py`` over real connections, so what
a test waits for is often a round trip. ``wait_for`` polls for it, ``settle``
waits until the integration has nothing under way. Where time has to pass, the
``clock`` fixture moves it; nothing here sleeps for a guessed length of time.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from datetime import timedelta
import time
from types import SimpleNamespace
from typing import Any

from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import CONF_API_KEY, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import HassJob, HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.async_ import get_scheduled_timer_handles
import pytest

import custom_components  # noqa: F401
from tests.fake_silo import FakeSilo, RecordedRequest

try:
    from pytest_homeassistant.common import (
        MockConfigEntry,
        async_capture_events,
        async_fire_time_changed,
    )
    from pytest_homeassistant.plugins import aiohttp_client
except ImportError:  # the oldest supported Home Assistant
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_capture_events,
        async_fire_time_changed,
    )
    from pytest_homeassistant_custom_component.plugins import aiohttp_client  # noqa: F401

__all__ = [
    "DOMAIN",
    "LIVE_SCOPES",
    "SERVER_ID",
    "Clock",
    "MockConfigEntry",
    "async_capture_events",
    "async_fire_time_changed",
    "attributes",
    "choice",
    "connect",
    "entity_ids",
    "lifecycle",
    "make_entry",
    "poll",
    "reauth_flows",
    "session_reads",
    "settle",
    "setup_entry",
    "silomatic_tasks",
    "silomatic_timers",
    "state_of",
    "wait_for",
]

DOMAIN = "silomatic"
#: Identity the fake server reports.
SERVER_ID = "silo-fake-7d1c2b"
#: What the key has that the config flow creates: sessions, commands, both
#: channels of the events socket, and the catalog.
LIVE_SCOPES = (
    "admin:monitor:read",
    "admin:sessions:control",
    "catalog:read",
    "watch:read",
    "watch:write",
)
#: The one task that runs as long as an entry with live updates is loaded.
SOCKET_TASK = "silomatic events socket"


# --------------------------------------------------------------------- fixtures


@pytest.fixture
async def silo(socket_enabled: None) -> AsyncIterator[FakeSilo]:
    """A fake Silo server on 127.0.0.1, which the test packages let through.

    It starts with the owner (an administrator account with one profile,
    "Marta") and no keys. The test fails when the fake itself raised an error.
    """
    async with FakeSilo() as server:
        yield server
    assert not server.crashes, f"the fake Silo server failed: {server.crashes!r}"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(silo: FakeSilo, enable_custom_integrations: None) -> None:
    """Let Home Assistant load integrations from ``custom_components``.

    The official package does this by itself; the older plugin needs its
    fixture requested, and requesting it is harmless with the official one.

    ``silo`` is named first on purpose. ``enable_custom_integrations`` starts
    Home Assistant, so the server is up before it and stops after it. The
    other way around, every loaded entry would meet a dead server while it
    unloads, and would try to reconnect to it.
    """


class Clock:
    """Move the time the integration and its timers go by."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Start at the real time."""
        self._hass = hass
        self._offset = 0.0

    def monotonic(self) -> float:
        """Stand in for ``time.monotonic`` in the integration."""
        return time.monotonic() + self._offset

    def move(self, seconds: float) -> None:
        """Let time pass without running any timer."""
        self._offset += seconds

    def run_timers(self, seconds: float) -> None:
        """Let time pass and run every timer that is due within ``seconds``.

        Timers keep the event loop's own time, which does not move. One that
        was set before an earlier step still needs its whole delay here.

        Nothing may be under way while the timers run: the timeouts of requests
        and sockets are timers as well.
        """
        self._offset += seconds
        async_fire_time_changed(self._hass, dt_util.utcnow() + timedelta(seconds=seconds))

    async def advance(self, seconds: float) -> None:
        """Run the timers and wait for what they started."""
        await settle(self._hass)
        self.run_timers(seconds)
        await settle(self._hass)


@pytest.fixture
def clock(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> Clock:
    """The integration's clock. Request it before the entry is set up."""
    import custom_components.silomatic as package
    from custom_components.silomatic import admin_data, coordinator, messaging, viewing_data

    moved = Clock(hass)
    for module in (package, admin_data, coordinator, messaging, viewing_data):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=moved.monotonic))
    return moved


@pytest.fixture
def admin_key(silo: FakeSilo) -> str:
    """An unscoped administrator key: everything but live updates."""
    return silo.add_key(label="administrator")


@pytest.fixture
def live_key(silo: FakeSilo) -> str:
    """A key like the one the config flow creates."""
    return silo.add_key(scopes=LIVE_SCOPES, label="live")


# --------------------------------------------------------------------- waiting


async def wait_for(
    condition: Callable[[], Any], what: str = "a condition", *, within: float = 10.0
) -> None:
    """Poll until ``condition()`` holds; fail the test when it never does."""
    deadline = time.monotonic() + within
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(f"waited {within} s for {what}")
        await asyncio.sleep(0.01)


def silomatic_tasks() -> list[str]:
    """Names of the integration's tasks that are still running."""
    return [
        task.get_name()
        for task in asyncio.all_tasks()
        if task.get_name().startswith(f"{DOMAIN} ") and not task.done()
    ]


def silomatic_timers(hass: HomeAssistant) -> list[str]:
    """Names of the integration's timers that are still waiting.

    The test packages complain about forgotten timers too, but not about those
    that Home Assistant would cancel when it stops, which are most of ours.
    """
    names: list[str] = []
    for handle in get_scheduled_timer_handles(hass.loop):
        if handle.cancelled():
            continue
        owner = getattr(handle._callback, "__self__", None)
        job = handle._args[-1] if handle._args else None
        if isinstance(owner, DataUpdateCoordinator) and owner.name.startswith(f"{DOMAIN} "):
            names.append(f"{owner.name} poll")
        elif isinstance(job, HassJob) and (job.name or "").startswith(f"{DOMAIN} "):
            names.append(str(job.name))
    return names


async def settle(hass: HomeAssistant) -> None:
    """Wait until the integration has no read, flush or command under way."""
    await hass.async_block_till_done()
    await wait_for(
        lambda: not [name for name in silomatic_tasks() if name != SOCKET_TASK],
        "the integration to finish its work",
    )
    await hass.async_block_till_done()


# --------------------------------------------------------------------- entries


def make_entry(
    silo: FakeSilo,
    key: str,
    second: str | None = None,
    *,
    title: str = "Silo",
    server_id: str = SERVER_ID,
    options: Mapping[str, Any] | None = None,
    **data: Any,
) -> MockConfigEntry:
    """Build the entry the config flow would have made for these keys."""
    stored = {
        CONF_URL: silo.url,
        CONF_API_KEY: key,
        CONF_VERIFY_SSL: True,
        "server_id": server_id,
    }
    if second is not None:
        stored["secondary_api_key"] = second
    return MockConfigEntry(
        domain=DOMAIN,
        title=title,
        unique_id=server_id,
        data={**stored, **data},
        options=dict(options or {}),
    )


def choice(
    user: Mapping[str, Any],
    *profile_ids: str,
    with_pin: Iterable[str] = (),
    option: str = "dashboard_profiles",
) -> dict[str, Any]:
    """Options as the form stores them when these profiles of an account are ticked."""
    known = {"account": user["id"], "with_pin": sorted(with_pin)}
    return {option: list(profile_ids), f"{option}_known": known}


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    """Add an entry and set it up, whatever comes of it."""
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def connect(hass: HomeAssistant, silo: FakeSilo, entry: MockConfigEntry) -> MockConfigEntry:
    """Set up an entry with live updates and wait until it is at rest.

    The first subscription asks for one more read of the sessions, half a
    second later. Waiting for it here keeps it out of what the test looks at.
    """
    await setup_entry(hass, entry)
    await wait_for(lambda: entry.runtime_data.realtime_connected, "the events socket")
    if entry.runtime_data.sessions.enabled:
        await wait_for(lambda: len(session_reads(silo)) >= 2, "the read after the subscription")
    await settle(hass)
    return entry


async def poll(hass: HomeAssistant, entry: MockConfigEntry, name: str = "sessions") -> None:
    """Let one coordinator (sessions, server or library) read now."""
    await getattr(entry.runtime_data, name).async_refresh()
    await hass.async_block_till_done()


def session_reads(silo: FakeSilo) -> list[RecordedRequest]:
    """Reads of the session list, without the probe of a key's rights."""
    return [
        request
        for request in silo.requests_to("/admin/sessions", method="GET")
        if request.query.get("limit") != "1"
    ]


def reauth_flows(hass: HomeAssistant) -> list[Any]:
    """Reauthentication flows the integration has open."""
    return [
        flow
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if flow["context"].get("source") == SOURCE_REAUTH
    ]


# -------------------------------------------------------------------- sessions


async def lifecycle(
    silo: FakeSilo, event: str, session: dict[str, Any], **data: Any
) -> dict[str, Any]:
    """Announce a change of a session on the socket, as the server does.

    ``event`` is ``started``, ``paused``, ``resumed`` or ``stopped``. The row
    follows, so a later read of the list says the same.
    """
    # The fake numbers its own changes from the same counter, so whichever comes
    # later has the higher sequence.
    sequence = next(silo._ids)
    session["lifecycle_seq"] = sequence
    session["is_paused"] = event == "paused"
    if event == "stopped":
        silo.end_session(session["session_id"])
        body = {"session_id": session["session_id"], "seq": sequence, "state": "stopped", **data}
    else:
        body = {
            "session_id": session["session_id"],
            "seq": sequence,
            "state": "paused" if event == "paused" else "playing",
            "session": dict(session),
            **data,
        }
    return await silo.emit("sessions", f"session.{event}", body)


# -------------------------------------------------------------------- entities


def entity_ids(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    """Entity ids the entry has registered, disabled ones included."""
    registry = er.async_get(hass)
    return {
        entity.entity_id for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
    }


def state_of(hass: HomeAssistant, entity_id: str) -> str:
    """State of an entity; an absent one fails with the ids there are."""
    return _state(hass, entity_id).state


def attributes(hass: HomeAssistant, entity_id: str) -> Mapping[str, Any]:
    """Attributes of an entity."""
    return _state(hass, entity_id).attributes


def _state(hass: HomeAssistant, entity_id: str) -> State:
    state = hass.states.get(entity_id)
    assert state is not None, f"no {entity_id} among {sorted(hass.states.async_entity_ids())}"
    return state
