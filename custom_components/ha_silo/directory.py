"""Read who and what lives on a server: accounts, profiles, devices, libraries.

The directory is read in parts that do not depend on each other. A part that
cannot be read keeps what was known before, and a profile list with a gap is
never called complete, because entities are removed on the strength of it. This
module does not import Home Assistant.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
import logging
from typing import Any, Final

from .api import (
    SiloAuthError,
    SiloClient,
    SiloConnectionError,
    SiloError,
    SiloNotFoundError,
    SiloPermissionError,
)
from .const import DIRECTORY_INTERVAL
from .hub import Capability, SiloHub
from .models import SiloLibrary, SiloProfile

_LOGGER = logging.getLogger(__name__)

MAX_DIRECTORY_USERS: Final = 200
#: Wait before the directory is read again when a part of it failed.
DIRECTORY_RETRY: Final = 300

type ProfileKey = tuple[str, str]
type DeviceKey = tuple[str, str]


@dataclass(slots=True)
class Directory:
    """What is known about a server's people, devices and libraries."""

    profiles: dict[ProfileKey, SiloProfile] = field(default_factory=dict)
    #: Device rows by account and device id. Two accounts can share a device.
    devices: dict[DeviceKey, dict[str, Any]] = field(default_factory=dict)
    #: Libraries that are switched on.
    libraries: list[SiloLibrary] = field(default_factory=list)
    #: Ids of every library there is, also of those that are switched off.
    library_ids: frozenset[str] = frozenset()
    #: Enabled login accounts, None while they were never listed.
    user_count: int | None = None
    #: Whether ``profiles`` lists every profile on the server.
    complete: bool = False

    def device_name(self, device_id: str | None, user_id: str | None = None) -> str | None:
        """Name a device registered under.

        The name the given account uses wins. Otherwise the device is named
        only when every account that knows it calls it the same.
        """
        if not device_id:
            return None
        if user_id is not None:
            name = self.devices.get((user_id, device_id), {}).get("device_name")
            if name:
                return str(name)
        names = {
            str(row["device_name"])
            for (_, known_id), row in self.devices.items()
            if known_id == device_id and row.get("device_name")
        }
        return names.pop() if len(names) == 1 else None

    def same_entities(self, other: Directory) -> bool:
        """Whether both lead to the same players and library buttons."""
        return (
            self.profiles == other.profiles
            and self.devices.keys() == other.devices.keys()
            and [library.library_id for library in self.libraries]
            == [library.library_id for library in other.libraries]
        )


class DirectoryReader:
    """Keep a directory and know when to read it again."""

    def __init__(self, hub: SiloHub, clock: Callable[[], float]) -> None:
        """Start with an empty directory that is due at once."""
        self._hub = hub
        self._clock = clock
        self._due_at = float("-inf")
        self._failed = False
        self.directory = Directory()

    @property
    def due(self) -> bool:
        """Whether it is time to read the directory."""
        return self._clock() >= self._due_at

    async def refresh(self) -> bool:
        """Read every part again. True when entities may have to follow.

        Raises ``SiloAuthError`` when a key was rejected. Any other failure
        concerns its own part only.
        """
        # Set before the read, so a failure of any kind does not repeat at once.
        self._due_at = self._clock() + DIRECTORY_RETRY
        self._failed = False
        before = self.directory
        directory = replace(before)
        await self._read_people(directory)
        await self._read_devices(directory)
        await self._read_libraries(directory)
        self.directory = directory
        self._due_at = self._clock() + (DIRECTORY_RETRY if self._failed else DIRECTORY_INTERVAL)
        return not directory.same_entities(before)

    def _note_failure(self, part: str, err: SiloError) -> None:
        _LOGGER.debug("Reading the Silo %s failed: %s", part, err)
        # A refused key is refused again in five minutes; anything else may pass.
        if not isinstance(err, SiloPermissionError):
            self._failed = True

    async def _read_people(self, directory: Directory) -> None:
        hub = self._hub
        if not hub.has(Capability.DIRECTORY):
            directory.profiles = self._household()
            directory.complete = False
            return
        client = hub.client(Capability.DIRECTORY)
        try:
            users = await client.admin_users()
        except SiloAuthError:
            raise
        except SiloError as err:
            self._note_failure("accounts", err)
            directory.complete = False
            if not directory.profiles:
                directory.profiles = self._household()
            return
        directory.user_count = sum(1 for user in users if user.get("enabled") is not False)
        await self._read_profiles(client, users, directory)

    async def _read_profiles(
        self, client: SiloClient, users: list[dict[str, Any]], directory: Directory
    ) -> None:
        known = directory.profiles
        profiles: dict[ProfileKey, SiloProfile] = {}
        complete = len(users) <= MAX_DIRECTORY_USERS
        reachable = True
        for user in users[:MAX_DIRECTORY_USERS]:
            user_id = str(user.get("id") or "")
            if not user_id:
                continue
            enabled = user.get("enabled") is not False
            rows: list[dict[str, Any]] | None = None
            if reachable:
                try:
                    rows = await client.admin_user_profiles(user_id)
                except SiloAuthError:
                    raise
                except SiloNotFoundError:
                    # Deleted since the accounts were listed.
                    rows = []
                except SiloError as err:
                    self._note_failure("profiles of an account", err)
                    # Without a connection every other account would time out too.
                    reachable = not isinstance(err, SiloConnectionError)
            if rows is None:
                complete = False
                for key, profile in known.items():
                    if key[0] == user_id:
                        profiles[key] = replace(profile, enabled=enabled)
                continue
            for row in rows:
                profile = SiloProfile.from_api(
                    row, user_id=user_id, username=user.get("username"), enabled=enabled
                )
                if profile.profile_id:
                    profiles[profile.key] = profile
        directory.profiles = profiles
        directory.complete = complete

    def _household(self) -> dict[ProfileKey, SiloProfile]:
        """Profiles of the key's own account: all that is known without a directory."""
        if not self._hub.has(Capability.CATALOG):
            return {}
        access = self._hub.access(Capability.CATALOG)
        user_id = str(access.account.get("id") or "")
        if not user_id:
            return {}
        profiles = (
            SiloProfile.from_api(row, user_id=user_id, username=access.account.get("username"))
            for row in access.profiles
        )
        return {profile.key: profile for profile in profiles if profile.profile_id}

    async def _read_devices(self, directory: Directory) -> None:
        if not self._hub.has(Capability.DIRECTORY):
            return
        try:
            rows = await self._hub.client(Capability.DIRECTORY).admin_devices()
        except SiloAuthError:
            raise
        except SiloError as err:
            self._note_failure("devices", err)
            return
        directory.devices = {
            (str(row.get("user_id") or ""), str(row["device_id"])): row
            for row in rows
            if row.get("device_id")
        }

    async def _read_libraries(self, directory: Directory) -> None:
        if not self._hub.has(Capability.LIBRARIES):
            return
        try:
            rows = await self._hub.client(Capability.LIBRARIES).libraries()
        except SiloAuthError:
            raise
        except SiloError as err:
            self._note_failure("libraries", err)
            return
        rows = [row for row in rows if row.get("id")]
        directory.library_ids = frozenset(str(row["id"]) for row in rows)
        directory.libraries = [
            SiloLibrary.from_api(row) for row in rows if row.get("enabled") is not False
        ]


class ServerInfoWatch:
    """Read the server document again when the server may have been replaced."""

    def __init__(self, hub: SiloHub) -> None:
        """Take the document the hub was built with as the current one."""
        self._hub = hub
        self._started_at: str | None = None
        self._first = True

    async def check(self, status: dict[str, Any] | None, *, directory_read: bool) -> bool:
        """Refresh the hub's server document when due. True when the version changed.

        An update restarts the server, so its start time tells. A key that may
        not read it follows the directory instead. Errors are ignored: the
        next check tries again.
        """
        started_at: str | None = None
        if self._hub.has(Capability.STATUS):
            value = (status or {}).get("started_at")
            started_at = value if isinstance(value, str) else None
            due = started_at is not None and started_at != self._started_at
        else:
            due = directory_read
        if self._first:
            # The hub has only just read the document.
            self._first = False
            self._started_at = started_at
            return False
        if not due:
            return False
        try:
            changed = await self._hub.refresh_info()
        except SiloError as err:
            _LOGGER.debug("Reading the Silo server document failed: %s", err)
            return False
        self._started_at = started_at
        return changed
