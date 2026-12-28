"""Reading accounts, profiles, devices and libraries part by part."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import aiohttp
import pytest

from custom_components.silomatic.api import SiloAuthError
from custom_components.silomatic.const import DIRECTORY_INTERVAL
from custom_components.silomatic.directory import (
    DIRECTORY_RETRY,
    MAX_DIRECTORY_USERS,
    Directory,
    DirectoryReader,
    ServerInfoWatch,
)
from custom_components.silomatic.hub import SiloHub, build_hub
from tests.fake_silo import FakeSilo


class Bench:
    """A reader with a clock a test controls."""

    def __init__(self, hub: SiloHub) -> None:
        self.now = 0.0
        self.reader = DirectoryReader(hub, lambda: self.now)

    @property
    def names(self) -> list[str]:
        return sorted(profile.name for profile in self.reader.directory.profiles.values())

    @property
    def wait(self) -> float:
        """Seconds until the reader is due, found by asking it."""
        for seconds in (0, DIRECTORY_RETRY, DIRECTORY_INTERVAL):
            before, self.now = self.now, self.now + seconds
            due = self.reader.due
            self.now = before
            if due:
                return seconds
        raise AssertionError("never due")


@pytest.fixture
async def hub(silo: FakeSilo, http: aiohttp.ClientSession, admin_key: str) -> SiloHub:
    """A hub with every capability, over two accounts, a device and a library."""
    silo.add_user("ines", profiles=("Ines", "Jon"))
    silo.add_device(user=silo.owner, device_id="tv", device_name="Living room")
    silo.add_library("Films")
    silo.add_library("Attic", enabled=False)
    return await build_hub(http, silo.url, [admin_key])


@pytest.fixture
def bench(hub: SiloHub) -> Bench:
    return Bench(hub)


def account(silo: FakeSilo, name: str) -> dict[str, Any]:
    return next(user for user in silo.users.values() if user["username"] == name)


async def test_complete_read(silo: FakeSilo, bench: Bench) -> None:
    assert bench.wait == 0
    assert await bench.reader.refresh()
    directory = bench.reader.directory
    assert bench.names == ["Ines", "Jon", "Marta"]
    assert list(directory.devices) == [(silo.owner["id"], "tv")]
    assert [library.name for library in directory.libraries] == ["Films"]
    # One that is switched off is still there.
    assert directory.library_ids == {library["id"] for library in silo.libraries}
    assert len(directory.library_ids) == 2
    assert directory.complete
    assert directory.user_count == 2
    assert bench.wait == DIRECTORY_INTERVAL
    assert not await bench.reader.refresh()


async def test_profiles_of_a_disabled_account_are_kept(silo: FakeSilo, bench: Bench) -> None:
    await bench.reader.refresh()
    account(silo, "ines")["enabled"] = False
    assert await bench.reader.refresh()
    directory = bench.reader.directory
    assert directory.complete
    assert directory.user_count == 1
    enabled = {profile.name: profile.enabled for profile in directory.profiles.values()}
    assert enabled == {"Ines": False, "Jon": False, "Marta": True}


async def test_refused_devices_do_not_hide_the_profiles(silo: FakeSilo, bench: Bench) -> None:
    silo.fail("/admin/devices", 403)
    await bench.reader.refresh()
    assert bench.names == ["Ines", "Jon", "Marta"]
    assert bench.reader.directory.complete
    assert bench.reader.directory.libraries
    # Asking a refused key again soon is of no use.
    assert bench.wait == DIRECTORY_INTERVAL


@pytest.mark.parametrize("path", ["/admin/devices", "/libraries"])
async def test_failed_part_keeps_its_last_state(silo: FakeSilo, bench: Bench, path: str) -> None:
    await bench.reader.refresh()
    before = bench.reader.directory
    silo.fail(path, 503)
    silo.add_profile("Nils", user=silo.owner)
    assert await bench.reader.refresh()
    after = bench.reader.directory
    assert "Nils" in bench.names
    assert after.complete
    assert after.devices == before.devices
    assert after.libraries == before.libraries
    assert after.library_ids == before.library_ids != frozenset()
    assert bench.wait == DIRECTORY_RETRY


async def test_failed_profiles_of_one_account(silo: FakeSilo, bench: Bench) -> None:
    await bench.reader.refresh()
    ines = account(silo, "ines")
    silo.fail(f"/admin/users/{ines['id']}/profiles", 503)
    silo.add_profile("Nils", user=silo.owner)
    await bench.reader.refresh()
    assert bench.names == ["Ines", "Jon", "Marta", "Nils"]
    assert not bench.reader.directory.complete
    assert bench.wait == DIRECTORY_RETRY
    silo.clear_faults()
    bench.now += DIRECTORY_RETRY
    assert bench.reader.due
    await bench.reader.refresh()
    assert bench.reader.directory.complete


async def test_account_deleted_during_the_read(silo: FakeSilo, bench: Bench) -> None:
    await bench.reader.refresh()
    ines = account(silo, "ines")
    silo.fail(f"/admin/users/{ines['id']}/profiles", 404)
    await bench.reader.refresh()
    assert bench.names == ["Marta"]
    assert bench.reader.directory.complete


async def test_lost_connection_is_not_tried_per_account(silo: FakeSilo, bench: Bench) -> None:
    await bench.reader.refresh()
    silo.clear_requests()
    silo.drop("/admin/users/*/profiles")
    await bench.reader.refresh()
    assert len({record.path for record in silo.requests_to("/admin/users/*/profiles")}) == 1
    assert bench.names == ["Ines", "Jon", "Marta"]
    assert not bench.reader.directory.complete


async def test_failed_account_list(silo: FakeSilo, bench: Bench) -> None:
    silo.fail("/admin/users", 503)
    await bench.reader.refresh()
    # Nothing is known yet: the household of the key's owner has to do.
    assert bench.names == ["Marta"]
    assert bench.reader.directory.user_count is None
    assert not bench.reader.directory.complete
    silo.clear_faults()
    await bench.reader.refresh()
    silo.fail("/admin/users", 503)
    await bench.reader.refresh()
    assert bench.names == ["Ines", "Jon", "Marta"]
    assert bench.reader.directory.user_count == 2
    assert not bench.reader.directory.complete


async def test_too_many_accounts_are_never_complete(silo: FakeSilo, bench: Bench) -> None:
    for number in range(MAX_DIRECTORY_USERS):
        silo.add_user(f"user{number}", profiles=())
    await bench.reader.refresh()
    assert not bench.reader.directory.complete
    assert bench.reader.directory.user_count == MAX_DIRECTORY_USERS + 2


async def test_rejected_key_is_raised(silo: FakeSilo, bench: Bench) -> None:
    await bench.reader.refresh()
    before = bench.reader.directory
    silo.fail("/admin/devices", 401)
    with pytest.raises(SiloAuthError):
        await bench.reader.refresh()
    assert bench.reader.directory is before
    assert bench.wait == DIRECTORY_RETRY


async def test_without_a_directory_the_household_is_known(
    silo: FakeSilo, http: aiohttp.ClientSession, user_key: str
) -> None:
    bench = Bench(await build_hub(http, silo.url, [user_key]))
    await bench.reader.refresh()
    directory = bench.reader.directory
    assert bench.names == ["Ines"]
    assert not directory.complete
    assert directory.user_count is None
    assert directory.devices == {}
    assert directory.libraries == []


def test_device_names() -> None:
    directory = Directory(
        devices={
            ("1", "tv"): {"device_name": "Living room"},
            ("2", "tv"): {"device_name": "Ines TV"},
            ("3", "tv"): {"device_name": ""},
            ("1", "phone"): {"device_name": "Phone"},
            ("2", "phone"): {"device_name": "Phone"},
        }
    )
    assert directory.device_name("tv", "1") == "Living room"
    assert directory.device_name("tv", "2") == "Ines TV"
    # Two names and no account to choose by.
    assert directory.device_name("tv") is None
    assert directory.device_name("tv", "3") is None
    assert directory.device_name("phone") == "Phone"
    assert directory.device_name("phone", "9") == "Phone"
    assert directory.device_name("radio") is None
    assert directory.device_name(None) is None


# --------------------------------------------------------- server document


async def test_restart_brings_the_new_version(silo: FakeSilo, hub: SiloHub) -> None:
    watch = ServerInfoWatch(hub)
    silo.clear_requests()

    async def check(started_at: str | None) -> bool:
        return await watch.check({"started_at": started_at}, directory_read=True)

    assert not await check("t1")
    assert not await check("t1")
    assert not await check(None)
    assert silo.requests_to("/system/info") == []
    silo.system_info["server_version"] = "2.0.0-fake"
    silo.fail("/system/info", 503, times=1)
    assert not await check("t2")
    assert await check("t2")
    assert hub.server_version == "2.0.0-fake"
    assert not await check("t2")
    # A restart without an update changes nothing.
    assert not await check("t3")
    assert len(silo.requests_to("/system/info")) == 3


async def test_status_that_comes_late_is_not_trusted(silo: FakeSilo, hub: SiloHub) -> None:
    watch = ServerInfoWatch(hub)
    assert not await watch.check(None, directory_read=False)
    silo.system_info["server_version"] = "2.0.0-fake"
    assert await watch.check({"started_at": "t1"}, directory_read=False)


async def test_without_the_status_the_directory_sets_the_pace(
    silo: FakeSilo, http: aiohttp.ClientSession, user_key: str, make_client: Callable[..., Any]
) -> None:
    hub = await build_hub(http, silo.url, [user_key])
    watch = ServerInfoWatch(hub)
    silo.system_info["server_version"] = "2.0.0-fake"
    assert not await watch.check(None, directory_read=True)
    assert not await watch.check(None, directory_read=False)
    assert await watch.check(None, directory_read=True)
    assert hub.server_version == "2.0.0-fake"
