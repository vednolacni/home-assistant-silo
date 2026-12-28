"""Binary sensors: the live updates connection, a pending restart, the backups.

They are described the way the sensors are: a description names the
coordinator that drives the entity, decides whether it exists and reads the
state from the runtime.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .backups import has_problem, problem_details
from .coordinator import SilomaticConfigEntry, SilomaticRuntime
from .entity import SilomaticEntity
from .hub import Capability
from .models import parse_datetime

PARALLEL_UPDATES = 0

type Source = Literal["sessions", "server", "library", "backups"]
type ServerDocument = Literal["status", "resources", "requests", "stats"]


@dataclass(frozen=True, kw_only=True)
class SilomaticBinarySensorEntityDescription(BinarySensorEntityDescription):
    """Describe a binary sensor: what drives it, when it exists and how it reads its state."""

    #: Coordinator whose updates rewrite the state.
    source: Source
    #: Decides at setup whether this server and its API keys can feed the sensor.
    exists_fn: Callable[[SilomaticRuntime], bool]
    value_fn: Callable[[SilomaticRuntime], bool | None]
    attributes_fn: Callable[[SilomaticRuntime], dict[str, Any]] | None = None
    #: Server document the state is read from. Without it the sensor is unavailable.
    document: ServerDocument | None = None
    #: The state is known without asking the server, so a failed poll does not hide it.
    always_available: bool = False


def _document(runtime: SilomaticRuntime, name: ServerDocument) -> dict[str, Any] | None:
    """One document of the server coordinator, None while it was never read."""
    document = getattr(runtime.server.data, name, None)
    return document if isinstance(document, dict) else None


def _timestamp(value: Any) -> datetime | None:
    """Parse a server timestamp into UTC.

    The server is written in Go, which writes a time that was never set as
    year 1. That counts as missing.
    """
    parsed = parse_datetime(value)
    if parsed is None or parsed.year <= 1:
        return None
    try:
        return parsed.astimezone(UTC)
    except OverflowError:
        return None


def _restart_required(runtime: SilomaticRuntime) -> bool | None:
    required = (_document(runtime, "status") or {}).get("restart_required")
    return required if isinstance(required, bool) else None


def _restart_attributes(runtime: SilomaticRuntime) -> dict[str, Any]:
    """Why the server wants a restart and since when, as far as it says."""
    status = _document(runtime, "status") or {}
    attributes: dict[str, Any] = {}
    reason = status.get("restart_required_reason")
    if isinstance(reason, str) and reason:
        attributes["reason"] = reason
    reasons = status.get("restart_required_reasons")
    if isinstance(reasons, list):
        texts = [text for text in reasons if isinstance(text, str) and text]
        if texts:
            attributes["reasons"] = texts
    since = _timestamp(status.get("restart_required_at"))
    if since is not None:
        attributes["since"] = since
    return attributes


def _backup_report(runtime: SilomaticRuntime) -> dict[str, Any]:
    """The last report on the backups, empty while there is none."""
    return (runtime.backups.data or {}) if runtime.backups is not None else {}


BINARY_SENSORS: tuple[SilomaticBinarySensorEntityDescription, ...] = (
    # The sessions coordinator only passes on what the socket reports: see
    # SilomaticRuntime.async_handle_realtime_state.
    SilomaticBinarySensorEntityDescription(
        key="realtime",
        source="sessions",
        always_available=True,
        exists_fn=lambda runtime: runtime.realtime is not None,
        value_fn=lambda runtime: runtime.realtime_connected,
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SilomaticBinarySensorEntityDescription(
        key="restart_required",
        source="server",
        document="status",
        exists_fn=lambda runtime: runtime.hub.has(Capability.STATUS),
        value_fn=_restart_required,
        attributes_fn=_restart_attributes,
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SilomaticBinarySensorEntityDescription(
        key="backup_problem",
        source="backups",
        exists_fn=lambda runtime: runtime.hub.has(Capability.BACKUPS),
        value_fn=lambda runtime: has_problem(_backup_report(runtime)),
        attributes_fn=lambda runtime: problem_details(_backup_report(runtime)),
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


def _coordinator(runtime: SilomaticRuntime, source: Source) -> DataUpdateCoordinator[Any] | None:
    """The coordinator a description names. An entry may have no library."""
    if source == "sessions":
        return runtime.sessions
    if source == "library":
        return runtime.library
    if source == "backups":
        return runtime.backups
    return runtime.server


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SilomaticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the binary sensors this server and its API keys can feed."""
    runtime = entry.runtime_data
    sensors: list[SilomaticBinarySensor] = []
    for description in BINARY_SENSORS:
        if not description.exists_fn(runtime):
            continue
        coordinator = _coordinator(runtime, description.source)
        if coordinator is not None:
            sensors.append(SilomaticBinarySensor(coordinator, entry, description))
    async_add_entities(sensors)


class SilomaticBinarySensor(SilomaticEntity[DataUpdateCoordinator[Any]], BinarySensorEntity):
    """A binary sensor that reads its state from the runtime as its description says."""

    entity_description: SilomaticBinarySensorEntityDescription
    # A list has no place in the database.
    _unrecorded_attributes = frozenset({"reasons"})

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[Any],
        entry: SilomaticConfigEntry,
        description: SilomaticBinarySensorEntityDescription,
    ) -> None:
        """Bind the sensor to its description and the coordinator that drives it."""
        super().__init__(coordinator, entry, description.key, BINARY_SENSOR_DOMAIN)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Whether the state can be told now."""
        description = self.entity_description
        if description.always_available:
            return True
        return super().available and (
            description.document is None
            or _document(self.runtime, description.document) is not None
        )

    @property
    def is_on(self) -> bool | None:
        """State of the sensor, None while the server does not report it."""
        return self.entity_description.value_fn(self.runtime)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Details that go with the state."""
        attributes_fn = self.entity_description.attributes_fn
        return attributes_fn(self.runtime) if attributes_fn is not None else None
