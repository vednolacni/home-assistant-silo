"""Sensors: live streams, server health and the library.

Every sensor is one description. It names the coordinator that drives the
sensor, decides whether this server and its API keys can feed it, and reads
the state from the runtime. A document that lacks a field, or holds another
type than expected, gives an unknown state and never an error.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
import math
from typing import Any, Literal

from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    MAX_LENGTH_STATE_STATE,
    PERCENTAGE,
    EntityCategory,
    UnitOfDataRate,
    UnitOfInformation,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util, slugify

from .backups import last_success
from .coordinator import SilomaticConfigEntry, SilomaticRuntime, card_title
from .entity import SilomaticEntity, object_prefix
from .hub import Capability
from .insights import Viewing
from .models import SiloProfile, SiloSession, parse_datetime
from .viewing_data import ProfileRoster, SiloInsightsCoordinator, profile_entity_id

PARALLEL_UPDATES = 0

#: Sessions listed in the attributes of the stream counter.
MAX_SESSION_ROWS = 25
#: Bound of the 64-bit integers of the API contract.
_INT64 = 2**63

type Source = Literal["sessions", "server", "library", "backups"]
type ServerDocument = Literal["status", "resources", "requests", "stats", "issues"]


@dataclass(frozen=True, kw_only=True)
class SilomaticSensorEntityDescription(SensorEntityDescription):
    """Describe a sensor: what drives it, when it exists and how it reads its state."""

    #: Coordinator whose updates rewrite the state.
    source: Source
    #: Decides at setup whether this server and its API keys can feed the sensor.
    exists_fn: Callable[[SilomaticRuntime], bool]
    value_fn: Callable[[SilomaticRuntime], StateType | datetime]
    attributes_fn: Callable[[SilomaticRuntime], dict[str, Any]] | None = None
    #: Server document the state is read from. Without it the sensor is unavailable.
    document: ServerDocument | None = None


# ------------------------------------------------------------------- readers


def _dig(document: Any, *path: str) -> Any:
    """Follow keys through nested JSON objects; None when a step is missing."""
    for key in path:
        if not isinstance(document, dict):
            return None
        document = document.get(key)
    return document


def _number(value: Any) -> int | float | None:
    """Read a JSON number. True and false are not numbers.

    Home Assistant refuses a state that is not finite, so NaN and infinity
    count as missing. So does an integer beyond the 64 bits the API contract
    gives its numbers: no server measured that.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if -_INT64 <= value < _INT64 else None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return None


def _integer(value: Any) -> int | None:
    """Read a whole JSON number."""
    number = _number(value)
    return number if isinstance(number, int) else None


def _text(value: Any) -> str | None:
    """Read a text that is not empty, cut to what a state can hold."""
    if not isinstance(value, str) or not value:
        return None
    return value[:MAX_LENGTH_STATE_STATE]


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


def _ratio(part: float, whole: float) -> float | None:
    """Divide and round to one decimal; None when the result is not finite."""
    try:
        value = round(part / whole, 1)
    except ArithmeticError:
        return None
    return value if math.isfinite(value) else None


def _percent(part: Any, whole: Any) -> float | None:
    """Share of ``part`` in ``whole`` in percent."""
    part, whole = _number(part), _number(whole)
    if part is None or whole is None or part < 0 or whole <= 0:
        return None
    return _ratio(part * 100, whole)


def _present(**attributes: Any) -> dict[str, Any]:
    """Keep the attributes that have a value."""
    return {key: value for key, value in attributes.items() if value is not None}


# ------------------------------------------------------------------ sessions


def _monitors_sessions(runtime: SilomaticRuntime) -> bool:
    return runtime.sessions.enabled


def _sessions(runtime: SilomaticRuntime) -> list[SiloSession]:
    return list((runtime.sessions.data or {}).values())


def _newest_first(session: SiloSession) -> tuple[float, str]:
    started = session.started_at.timestamp() if session.started_at else 0.0
    return (-started, session.session_id)


def _streaming_bitrate(runtime: SilomaticRuntime) -> float | None:
    """Bitrate of all streams together in Mbit/s; unknown when no stream reports one."""
    sessions = _sessions(runtime)
    rates = [
        session.stream_bitrate_kbps
        for session in sessions
        if session.stream_bitrate_kbps is not None
    ]
    if sessions and not rates:
        return None
    return _ratio(sum(rates), 1000)


def _session_attributes(runtime: SilomaticRuntime) -> dict[str, Any]:
    """List the live sessions, the newest first."""
    rows: list[dict[str, Any]] = []
    # The order must not depend on the order of the last answer, or the list
    # would change without a session changing.
    for session in sorted(_sessions(runtime), key=_newest_first)[:MAX_SESSION_ROWS]:
        progress = _number(session.progress_percent)
        rows.append(
            _present(
                title=session.display_title,
                user=session.username,
                profile=session.profile_name,
                device=(
                    runtime.server.device_name(session.device_id, session.user_id)
                    or session.client_label
                    or session.client_name
                ),
                state="paused" if session.is_paused else "playing",
                # Whole percent: a finer value would rewrite the state on every poll.
                progress_percent=round(progress) if progress is not None else None,
                play_method=session.play_method,
                transcoding=session.is_transcoding,
                remote=session.is_remote,
            )
        )
    return {"sessions": rows}


# ---------------------------------------------------------- server documents


def _has(capability: Capability) -> Callable[[SilomaticRuntime], bool]:
    """Build an ``exists_fn`` that asks for one capability."""

    def exists(runtime: SilomaticRuntime) -> bool:
        return runtime.hub.has(capability)

    return exists


def _document(runtime: SilomaticRuntime, name: ServerDocument) -> dict[str, Any] | None:
    """One document of the server coordinator, None while it was never read."""
    document = getattr(runtime.server.data, name, None)
    return document if isinstance(document, dict) else None


def _counter(document: ServerDocument, *path: str) -> Callable[[SilomaticRuntime], int | None]:
    """Build a ``value_fn`` that reads one whole number of a server document."""

    def value(runtime: SilomaticRuntime) -> int | None:
        return _integer(_dig(_document(runtime, document), *path))

    return value


def _host_sample(runtime: SilomaticRuntime, reading: str | None = None) -> dict[str, Any]:
    """The host sample of the resources document, empty when it says nothing.

    The server tells when it cannot sample its host, when the last sample is
    old and which readings a sample measured. A zero in such a document is
    not a measurement.
    """
    resources = _document(runtime, "resources")
    if resources is None or resources.get("available") is False or resources.get("stale") is True:
        return {}
    if reading is not None and _dig(resources, "attribution", reading, "available") is False:
        return {}
    system = resources.get("system")
    return system if isinstance(system, dict) else {}


def _reading(reading: str, field: str) -> Callable[[SilomaticRuntime], int | float | None]:
    """Build a ``value_fn`` that reads one number of the host sample."""

    def value(runtime: SilomaticRuntime) -> int | float | None:
        return _number(_host_sample(runtime, reading).get(field))

    return value


def _cpu_attributes(runtime: SilomaticRuntime) -> dict[str, Any]:
    return _present(
        cores=_integer(_host_sample(runtime, "cpu").get("cores")),
        load1=_number(_host_sample(runtime, "load").get("load1")),
    )


def _memory_usage(runtime: SilomaticRuntime) -> float | None:
    sample = _host_sample(runtime, "memory")
    return _percent(sample.get("mem_used_mb"), sample.get("mem_total_mb"))


def _memory_attributes(runtime: SilomaticRuntime) -> dict[str, Any]:
    # The contract defines both fields as MiB, whatever their names say.
    sample = _host_sample(runtime, "memory")
    return _present(
        used_mib=_integer(sample.get("mem_used_mb")),
        total_mib=_integer(sample.get("mem_total_mb")),
    )


def _disks(runtime: SilomaticRuntime) -> list[dict[str, Any]]:
    """Mounts the host sample measured, in the server's order, with their usage.

    A mount is named by its role. Its path says how the host is laid out, which
    is nobody's business in a state that is recorded and shown.
    """
    disks = _host_sample(runtime).get("disks")
    rows: list[dict[str, Any]] = []
    for disk in disks if isinstance(disks, list) else []:
        # The sizes of a mount that was never measured mean nothing.
        if not isinstance(disk, dict) or disk.get("unavailable") is True:
            continue
        used, total = _number(disk.get("used_gb")), _number(disk.get("total_gb"))
        usage = _percent(used, total)
        if used is None or total is None or usage is None:
            continue
        rows.append(
            _present(
                role=_text(disk.get("role")),
                used_gib=round(used, 1),
                total_gib=round(total, 1),
                usage_percent=usage,
                stale=True if disk.get("stale") is True else None,
            )
        )
    return rows


def _disk_usage(runtime: SilomaticRuntime) -> float | None:
    """Usage of the fullest measured mount in percent."""
    return max((disk["usage_percent"] for disk in _disks(runtime)), default=None)


def _disk_attributes(runtime: SilomaticRuntime) -> dict[str, Any]:
    """Name the fullest mount and list all of them."""
    disks = _disks(runtime)
    if not disks:
        return {}
    fullest = max(disks, key=lambda disk: disk["usage_percent"])
    return _present(role=fullest.get("role"), disks=disks)


def _takes_requests(runtime: SilomaticRuntime) -> bool:
    """Whether media requests can be read and are switched on.

    The server answers with its counters while the switch is off as well.
    """
    enabled = _dig(_document(runtime, "requests"), "requests_enabled")
    return runtime.hub.has(Capability.REQUESTS) and enabled is not False


def _takes_problem_reports(runtime: SilomaticRuntime) -> bool:
    """Whether reports of viewers can be counted and are switched on."""
    enabled = _dig(_document(runtime, "issues"), "enabled")
    return runtime.hub.has(Capability.ISSUES) and enabled is not False


def _last_backup(runtime: SilomaticRuntime) -> datetime | None:
    backups = runtime.backups
    return last_success(backups.data) if backups is not None and backups.data else None


def _counts_users(runtime: SilomaticRuntime) -> bool:
    return runtime.hub.has(Capability.STATS) or runtime.hub.has(Capability.DIRECTORY)


def _users(runtime: SilomaticRuntime) -> int | None:
    """Accounts of the server; the directory counts them without the dashboard."""
    total = _integer(_dig(_document(runtime, "stats"), "total_users"))
    return total if total is not None else runtime.server.user_count


# ------------------------------------------------------------------- library


def _has_library(runtime: SilomaticRuntime) -> bool:
    return runtime.library is not None


def _stats_stand_in(runtime: SilomaticRuntime) -> bool:
    """Whether the dashboard totals have to stand in for the catalog."""
    return runtime.library is None and runtime.hub.has(Capability.STATS)


def _library_total(kind: str) -> Callable[[SilomaticRuntime], int | None]:
    """Build a ``value_fn`` that reads how many items of one kind the catalog holds."""

    def value(runtime: SilomaticRuntime) -> int | None:
        library = runtime.library
        if library is None or library.data is None:
            return None
        return _integer(library.data.totals.get(kind))

    return value


def _latest(runtime: SilomaticRuntime, kind: str) -> list[dict[str, Any]]:
    """Cards of the items of one kind that were added last, the newest first."""
    library = runtime.library
    if library is None or library.data is None:
        return []
    cards = library.data.latest.get(kind)
    if not isinstance(cards, list):
        return []
    return [card for card in cards if isinstance(card, dict)]


def _latest_title(kind: str) -> Callable[[SilomaticRuntime], str | None]:
    """Build a ``value_fn`` that names the newest item of one kind."""

    def value(runtime: SilomaticRuntime) -> str | None:
        cards = _latest(runtime, kind)
        return _text(card_title(cards[0])) if cards else None

    return value


def _latest_attributes(kind: str) -> Callable[[SilomaticRuntime], dict[str, Any]]:
    """Build an ``attributes_fn`` that lists the newest items of one kind."""

    def attributes(runtime: SilomaticRuntime) -> dict[str, Any]:
        cards = _latest(runtime, kind)
        if not cards:
            return {}
        return _present(added_at=_timestamp(cards[0].get("added_at")), items=cards)

    return attributes


SENSORS: tuple[SilomaticSensorEntityDescription, ...] = (
    SilomaticSensorEntityDescription(
        key="active_streams",
        source="sessions",
        exists_fn=_monitors_sessions,
        value_fn=lambda runtime: len(_sessions(runtime)),
        attributes_fn=_session_attributes,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    # Every stream the server converts, be it only the audio of a direct stream.
    SilomaticSensorEntityDescription(
        key="transcoding_streams",
        source="sessions",
        exists_fn=_monitors_sessions,
        value_fn=lambda runtime: sum(session.is_transcoding for session in _sessions(runtime)),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="remote_streams",
        source="sessions",
        exists_fn=_monitors_sessions,
        value_fn=lambda runtime: sum(session.is_remote for session in _sessions(runtime)),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="streaming_bitrate",
        source="sessions",
        exists_fn=_monitors_sessions,
        value_fn=_streaming_bitrate,
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    SilomaticSensorEntityDescription(
        key="cpu_usage",
        source="server",
        document="resources",
        exists_fn=_has(Capability.RESOURCES),
        value_fn=_reading("cpu", "cpu_pct"),
        attributes_fn=_cpu_attributes,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    ),
    SilomaticSensorEntityDescription(
        key="memory_usage",
        source="server",
        document="resources",
        exists_fn=_has(Capability.RESOURCES),
        value_fn=_memory_usage,
        attributes_fn=_memory_attributes,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    SilomaticSensorEntityDescription(
        key="disk_usage",
        source="server",
        document="resources",
        exists_fn=_has(Capability.RESOURCES),
        value_fn=_disk_usage,
        attributes_fn=_disk_attributes,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    # All traffic of the host, not the streams alone, so off until someone wants it.
    SilomaticSensorEntityDescription(
        key="network_in",
        source="server",
        document="resources",
        exists_fn=_has(Capability.RESOURCES),
        value_fn=_reading("network", "net_rx_bps"),
        device_class=SensorDeviceClass.DATA_RATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=UnitOfDataRate.BITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        suggested_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
    ),
    SilomaticSensorEntityDescription(
        key="network_out",
        source="server",
        document="resources",
        exists_fn=_has(Capability.RESOURCES),
        value_fn=_reading("network", "net_tx_bps"),
        device_class=SensorDeviceClass.DATA_RATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=UnitOfDataRate.BITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        suggested_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
    ),
    SilomaticSensorEntityDescription(
        key="errors_24h",
        source="server",
        document="status",
        exists_fn=_has(Capability.STATUS),
        value_fn=_counter("status", "health", "errors_24h"),
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="warnings_24h",
        source="server",
        document="status",
        exists_fn=_has(Capability.STATUS),
        value_fn=_counter("status", "health", "warnings_24h"),
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="server_started",
        source="server",
        document="status",
        exists_fn=_has(Capability.STATUS),
        value_fn=lambda runtime: _timestamp(_dig(_document(runtime, "status"), "started_at")),
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SilomaticSensorEntityDescription(
        key="pending_requests",
        source="server",
        document="requests",
        exists_fn=_takes_requests,
        value_fn=_counter("requests", "needs_approval"),
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="requests_in_progress",
        source="server",
        document="requests",
        exists_fn=_takes_requests,
        value_fn=_counter("requests", "in_progress"),
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="failed_requests",
        source="server",
        document="requests",
        exists_fn=_takes_requests,
        value_fn=_counter("requests", "failed"),
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="open_problem_reports",
        source="server",
        document="issues",
        exists_fn=_takes_problem_reports,
        value_fn=_counter("issues", "open"),
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="last_backup",
        source="backups",
        exists_fn=_has(Capability.BACKUPS),
        value_fn=_last_backup,
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SilomaticSensorEntityDescription(
        key="library_size",
        source="server",
        document="stats",
        exists_fn=_has(Capability.STATS),
        value_fn=_counter("stats", "total_storage_bytes"),
        device_class=SensorDeviceClass.DATA_SIZE,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        suggested_unit_of_measurement=UnitOfInformation.TERABYTES,
    ),
    SilomaticSensorEntityDescription(
        key="users",
        source="server",
        exists_fn=_counts_users,
        value_fn=_users,
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="server_version",
        source="server",
        exists_fn=lambda runtime: True,
        value_fn=lambda runtime: _text(runtime.hub.server_version),
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SilomaticSensorEntityDescription(
        key="movies",
        source="library",
        exists_fn=_has_library,
        value_fn=_library_total("movie"),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="series",
        source="library",
        exists_fn=_has_library,
        value_fn=_library_total("series"),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="episodes",
        source="library",
        exists_fn=_has_library,
        value_fn=_library_total("episode"),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="latest_movie",
        source="library",
        exists_fn=_has_library,
        value_fn=_latest_title("movie"),
        attributes_fn=_latest_attributes("movie"),
    ),
    SilomaticSensorEntityDescription(
        key="latest_episode",
        source="library",
        exists_fn=_has_library,
        value_fn=_latest_title("episode"),
        attributes_fn=_latest_attributes("episode"),
    ),
    # Without catalog access the dashboard totals stand in for two of the
    # counts. The keys repeat, so each entity keeps its identity when a key
    # with catalog access is added later.
    SilomaticSensorEntityDescription(
        key="movies",
        source="server",
        document="stats",
        exists_fn=_stats_stand_in,
        value_fn=_counter("stats", "total_movies"),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SilomaticSensorEntityDescription(
        key="series",
        source="server",
        document="stats",
        exists_fn=_stats_stand_in,
        value_fn=_counter("stats", "total_shows"),
        state_class=SensorStateClass.MEASUREMENT,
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
    """Create the sensors this server and its API keys can feed."""
    runtime = entry.runtime_data
    sensors: list[SilomaticSensor] = []
    for description in SENSORS:
        if not description.exists_fn(runtime):
            continue
        coordinator = _coordinator(runtime, description.source)
        if coordinator is not None:
            sensors.append(SilomaticSensor(coordinator, entry, description))
    async_add_entities(sensors)
    _async_setup_viewing(hass, entry, async_add_entities)


@dataclass(frozen=True, kw_only=True)
class SiloViewingEntityDescription(SensorEntityDescription):
    """Describe a number that counts what was watched today."""

    viewing_fn: Callable[[Viewing], float]


# The value falls back to zero at midnight. ``last_reset`` says so, which also
# lets the server correct a number downwards without starting a new count.
VIEWING_SENSORS: tuple[SiloViewingEntityDescription, ...] = (
    SiloViewingEntityDescription(
        key="watch_time_today",
        viewing_fn=lambda viewing: viewing.seconds,
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=0,
        suggested_unit_of_measurement=UnitOfTime.MINUTES,
    ),
    SiloViewingEntityDescription(
        key="plays_today",
        viewing_fn=lambda viewing: viewing.plays,
        state_class=SensorStateClass.TOTAL,
    ),
)
#: Names of the same numbers for one profile, by the key of the description.
PROFILE_VIEWING_NAMES: dict[str, str] = {
    "watch_time_today": "profile_watch_time_today",
    "plays_today": "profile_plays_today",
}


def _async_setup_viewing(
    hass: HomeAssistant,
    entry: SilomaticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the sensors of what was watched today, for all and by profile."""
    insights = entry.runtime_data.insights
    if insights is None:
        return
    async_add_entities(
        SiloViewingSensor(insights, entry, description) for description in VIEWING_SENSORS
    )
    ProfileRoster(
        hass,
        entry,
        async_add_entities,
        SENSOR_DOMAIN,
        lambda profile, name: [
            SiloProfileViewingSensor(insights, entry, description, profile, name)
            for description in VIEWING_SENSORS
        ],
    ).async_start()


class SiloViewingSensor(SilomaticEntity[SiloInsightsCoordinator], SensorEntity):
    """What was watched on the server today."""

    entity_description: SiloViewingEntityDescription

    def __init__(
        self,
        coordinator: SiloInsightsCoordinator,
        entry: SilomaticConfigEntry,
        description: SiloViewingEntityDescription,
    ) -> None:
        """Bind the sensor to its description and the statistics."""
        super().__init__(coordinator, entry, description.key, SENSOR_DOMAIN)
        self.entity_description = description

    def _viewing(self) -> Viewing:
        return self.coordinator.data.total

    @property
    def native_value(self) -> float | None:
        """Seconds or plays, None while nothing was read."""
        if self.coordinator.data is None:
            return None
        return self.entity_description.viewing_fn(self._viewing())

    @property
    def last_reset(self) -> datetime | None:
        """Start of the day the value belongs to."""
        if self.coordinator.data is None:
            return None
        return dt_util.start_of_local_day(self.coordinator.data.day)


class SiloProfileViewingSensor(SiloViewingSensor):
    """What one profile watched today. Off until somebody wants it."""

    _attr_entity_registry_enabled_default = False

    def __init__(
        self,
        coordinator: SiloInsightsCoordinator,
        entry: SilomaticConfigEntry,
        description: SiloViewingEntityDescription,
        profile: SiloProfile,
        name: str,
    ) -> None:
        """Create the sensor under the server device, like the profile's player."""
        super().__init__(coordinator, entry, description)
        self._key = profile.key
        self._attr_unique_id = profile_entity_id(entry, profile.key, description.key)
        self._attr_translation_key = PROFILE_VIEWING_NAMES[description.key]
        self._attr_translation_placeholders = {"profile": name}
        slug = slugify(name) or "profile"
        self.entity_id = f"{SENSOR_DOMAIN}.{object_prefix(entry)}_{slug}_{description.key}"

    def _viewing(self) -> Viewing:
        return self.coordinator.data.of(self._key)


class SilomaticSensor(SilomaticEntity[DataUpdateCoordinator[Any]], SensorEntity):
    """A sensor that reads its state from the runtime as its description says."""

    entity_description: SilomaticSensorEntityDescription
    # Lists grow with the server and change often: they stay out of the database.
    _unrecorded_attributes = frozenset({"disks", "items", "sessions"})

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[Any],
        entry: SilomaticConfigEntry,
        description: SilomaticSensorEntityDescription,
    ) -> None:
        """Bind the sensor to its description and the coordinator that drives it."""
        super().__init__(coordinator, entry, description.key, SENSOR_DOMAIN)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Whether the coordinator succeeded and the document of the state was read."""
        document = self.entity_description.document
        return super().available and (
            document is None or _document(self.runtime, document) is not None
        )

    @property
    def native_value(self) -> StateType | datetime:
        """State of the sensor, None while the server does not report it."""
        return self.entity_description.value_fn(self.runtime)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Details that go with the state."""
        attributes_fn = self.entity_description.attributes_fn
        return attributes_fn(self.runtime) if attributes_fn is not None else None
