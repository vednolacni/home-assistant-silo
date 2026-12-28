"""Setup and fixtures of the tests that run without Home Assistant.

The API client, the models, the hub, the events socket and the modules that
decide what a change means (``tracking``, ``catalog``, ``directory``) do not
import Home Assistant, but the package they live in does. Where Home Assistant
is not installed, this file registers empty stand-ins for ``custom_components``
and ``custom_components.silomatic`` whose ``__path__`` is the real folder, so those
modules import without the package's ``__init__`` being run. Where Home
Assistant is installed, nothing is registered and the real package is used.

The fixtures give each test a fake Silo server (see ``tests/fake_silo.py``), an
HTTP session and clients for the three kinds of key the integration meets.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
import importlib.util
from pathlib import Path
import sys
import types
from typing import TYPE_CHECKING, Any

import aiohttp
import pytest

from tests.fake_silo import MONITOR_SCOPES, FakeSilo

if TYPE_CHECKING:
    from custom_components.silomatic.api import SiloClient

REPOSITORY = Path(__file__).resolve().parents[2]
#: Scopes of the plain user key the fixtures make.
USER_SCOPES = ("catalog:read",)


def _register_stand_in_packages() -> None:
    """Make ``custom_components.silomatic.<module>`` importable without its package."""
    parent: types.ModuleType | None = None
    for name, folder in (
        ("custom_components", REPOSITORY / "custom_components"),
        ("custom_components.silomatic", REPOSITORY / "custom_components" / "silomatic"),
    ):
        module = sys.modules.get(name)
        if module is None:
            module = types.ModuleType(name)
            module.__path__ = [str(folder)]
            sys.modules[name] = module
            if parent is not None:
                setattr(parent, name.rpartition(".")[2], module)
        parent = module


if importlib.util.find_spec("homeassistant") is None:
    _register_stand_in_packages()


@pytest.fixture
async def silo() -> AsyncIterator[FakeSilo]:
    """A fake Silo server that listens on 127.0.0.1 for the length of a test.

    It starts with the owner (an administrator account with one profile) and
    no keys. The test fails when the fake itself raised an error.
    """
    async with FakeSilo() as server:
        yield server
    assert not server.crashes, f"the fake Silo server failed: {server.crashes!r}"


@pytest.fixture(autouse=True)
def naps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Seconds the client waited out rate limits, one entry per wait.

    It never really sleeps in these tests. ``silo.clock = lambda: sum(naps)``
    lets the fake's request budget see the time that would have passed.
    """
    from custom_components.silomatic import api

    waited: list[float] = []

    async def nap(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr(api, "_sleep", nap)
    return waited


@pytest.fixture
async def http(silo: FakeSilo) -> AsyncIterator[aiohttp.ClientSession]:
    """An HTTP session, closed before the fake server stops."""
    async with aiohttp.ClientSession() as session:
        yield session


@pytest.fixture
def make_client(silo: FakeSilo, http: aiohttp.ClientSession) -> Callable[..., SiloClient]:
    """Build a client of the fake server: ``make_client(api_key, **options)``.

    The options are those of ``SiloClient`` (``verify_ssl``, ``user_agent``).
    """
    from custom_components.silomatic.api import SiloClient

    def make(api_key: str | None, **options: Any) -> SiloClient:
        return SiloClient(http, silo.url, api_key, **options)

    return make


@pytest.fixture
def admin_key(silo: FakeSilo) -> str:
    """An unscoped key of the owner: it may do whatever an administrator may."""
    return silo.add_key(label="administrator")


@pytest.fixture
def monitor_key(silo: FakeSilo) -> str:
    """A key of the owner scoped to watching playback and controlling it."""
    return silo.add_key(scopes=MONITOR_SCOPES, label="monitoring")


@pytest.fixture
def viewer(silo: FakeSilo) -> dict[str, Any]:
    """An ordinary account with one profile. Its profiles are in ``silo.profiles``."""
    return silo.add_user("ines", profiles=("Ines",))


@pytest.fixture
def user_key(silo: FakeSilo, viewer: dict[str, Any]) -> str:
    """A key of the ordinary account that may read the catalog and nothing else."""
    return silo.add_key(user=viewer, scopes=USER_SCOPES, label="viewer")


@pytest.fixture
def admin_client(make_client: Callable[..., SiloClient], admin_key: str) -> SiloClient:
    """A client that uses the unscoped administrator key."""
    return make_client(admin_key)


@pytest.fixture
def monitor_client(make_client: Callable[..., SiloClient], monitor_key: str) -> SiloClient:
    """A client that uses the monitoring key."""
    return make_client(monitor_key)


@pytest.fixture
def user_client(make_client: Callable[..., SiloClient], user_key: str) -> SiloClient:
    """A client that uses the plain user key."""
    return make_client(user_key)
