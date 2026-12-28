"""Coordinators for what an administrator looks after: requests and backups.

Both are optional. They exist when a configured key may read what they need,
and a server that cannot answer them does not keep the rest from loading.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
import time
from typing import Any, Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import SiloAuthError, SiloError
from .backups import BACKUP_INTERVAL, BackupPace
from .const import DOMAIN
from .coordinator import SilomaticConfigEntry, SilomaticRuntime
from .hub import Capability
from .requests import (
    MAX_REQUESTS,
    OPEN_VIEWS,
    RequestNews,
    RequestReading,
    RequestTracker,
    request_event_data,
    requester,
)

_LOGGER = logging.getLogger(__name__)

#: Seconds between two readings while the counters do not change.
REQUESTS_INTERVAL: Final = 300
#: Seconds to the next reading while an outcome is still to be looked up.
REQUESTS_LOOKUP_INTERVAL: Final = 60
#: The counters of the server whose change makes the list worth reading.
_COUNTERS: Final = ("needs_approval", "in_progress", "failed", "done")


def _takes_requests(runtime: SilomaticRuntime) -> bool:
    """Whether requests can be read and are switched on, as the sensors see it."""
    counts = runtime.server.data.requests if runtime.server.data else None
    return runtime.hub.has(Capability.REQUESTS) and (
        not isinstance(counts, dict) or counts.get("requests_enabled") is not False
    )


class SiloRequestsCoordinator(DataUpdateCoordinator[RequestReading]):
    """The open media requests, and events for what happens to them.

    The counters of the server coordinator are read every minute anyway. When
    they change, the list is read at once. It is read every five minutes as
    well, because one request that comes while another one goes leaves the
    counters as they were.
    """

    config_entry: SilomaticConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: SilomaticConfigEntry, runtime: SilomaticRuntime
    ) -> None:
        """Set up the coordinator for one server."""
        self._runtime = runtime
        self._tracker = RequestTracker()
        self._reading = asyncio.Lock()
        self._counts = self._current_counts()
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} requests",
            update_interval=timedelta(seconds=REQUESTS_INTERVAL),
            always_update=False,
        )

    def _current_counts(self) -> tuple[Any, ...] | None:
        data = self._runtime.server.data
        counts = data.requests if data else None
        if not isinstance(counts, dict):
            return None
        return tuple(counts.get(name) for name in _COUNTERS)

    async def _async_update_data(self) -> RequestReading:
        # A timer, the counters and an action can each ask for a reading. An
        # older answer compared after a newer one would announce what is over.
        async with self._reading:
            return await self._async_read()

    async def _async_read(self) -> RequestReading:
        client = self._runtime.hub.client(Capability.REQUESTS)
        self._counts = self._current_counts()
        try:
            pages = {
                view: await client.admin_requests(view=view, limit=MAX_REQUESTS)
                for view in OPEN_VIEWS
            }
        except SiloAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SiloError as err:
            raise UpdateFailed(str(err)) from err
        self._announce(self._tracker.read(pages))
        filters = self._tracker.question()
        if filters is not None:
            try:
                page = await client.admin_requests(**filters, limit=MAX_REQUESTS)
            except SiloAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except SiloError as err:
                # The next reading asks again.
                _LOGGER.debug("Looking up closed Silo requests failed: %s", err)
            else:
                self._announce(self._tracker.answer(page))
        self.update_interval = timedelta(
            seconds=REQUESTS_LOOKUP_INTERVAL if self._tracker.waiting else REQUESTS_INTERVAL
        )
        return self._tracker.reading or RequestReading()

    @callback
    def _announce(self, news: list[RequestNews]) -> None:
        for item in news:
            name = requester(item.request, self._runtime.server.profiles)
            self._runtime.events.async_emit(item.event_type, request_event_data(item.request, name))

    @callback
    def async_follow_counts(self) -> None:
        """Read the list again when the server counts other requests than before."""
        counts = self._current_counts()
        if self._shutdown_requested or counts is None or counts == self._counts:
            return
        self._counts = counts
        self.config_entry.async_create_background_task(
            self.hass, self.async_refresh(), name=f"{DOMAIN} requests refresh"
        )


class SiloBackupsCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """The server's report on its backups."""

    config_entry: SilomaticConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: SilomaticConfigEntry, runtime: SilomaticRuntime
    ) -> None:
        """Set up the coordinator for one server."""
        self._client = runtime.hub.client(Capability.BACKUPS)
        self._pace = BackupPace()
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} backups",
            update_interval=timedelta(seconds=BACKUP_INTERVAL),
            always_update=False,
        )

    async def _async_update_data(self) -> dict[str, Any]:
        report = self.data or {}
        try:
            report = await self._client.backups()
        except SiloAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SiloError as err:
            raise UpdateFailed(str(err)) from err
        finally:
            # After a failure the last report decides, so an hour bounds it too.
            self.update_interval = timedelta(
                seconds=self._pace.next_interval(report, time.monotonic())
            )
        return report

    async def async_start_backup(self) -> None:
        """Start a backup and follow it. Raises ``SiloError`` when it is refused."""
        await self._client.start_backup()
        self._pace.started()
        await self.async_refresh()


async def async_setup_admin_data(hass: HomeAssistant, entry: SilomaticConfigEntry) -> None:
    """Create the coordinators this server and its API keys can feed."""
    runtime = entry.runtime_data
    if _takes_requests(runtime):
        requests = SiloRequestsCoordinator(hass, entry, runtime)
        await requests.async_refresh()
        runtime.requests = requests
        entry.async_on_unload(runtime.server.async_add_listener(requests.async_follow_counts))
        # A coordinator reads on its own only while somebody listens. The
        # events on the bus have to come without the event entity, too.
        entry.async_on_unload(requests.async_add_listener(lambda: None))
    if runtime.hub.has(Capability.BACKUPS):
        backups = SiloBackupsCoordinator(hass, entry, runtime)
        await backups.async_refresh()
        runtime.backups = backups
