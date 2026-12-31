"""Diagnostics of a config entry.

The download is made to be attached to a bug report. It tells how the
integration is connected and what the server and its API keys can do. It
leaves out who uses the server and what they watch.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import SiloApiError, SiloError
from .const import (
    CONF_CREATED_KEY_ID,
    CONF_SECONDARY_API_KEY,
    CONF_SERVER_ID,
    OPT_CALENDAR_PROFILES,
    OPT_DASHBOARD_PROFILES,
    OPT_KNOWN,
    OPT_LAUNCHERS,
    OPT_PROFILE_ID,
    OPT_PUBLIC_URL,
)
from .coordinator import HaSiloConfigEntry, HaSiloRuntime

TO_REDACT_ENTRY = {
    CONF_API_KEY,
    CONF_SECONDARY_API_KEY,
    CONF_URL,
    CONF_SERVER_ID,
    CONF_CREATED_KEY_ID,
    # The id of a person's profile.
    OPT_PROFILE_ID,
    OPT_DASHBOARD_PROFILES,
    OPT_CALENDAR_PROFILES,
    *OPT_KNOWN.values(),
    # An address, like the server's own.
    OPT_PUBLIC_URL,
    # Ids of playback devices, and names of entities.
    OPT_LAUNCHERS,
}
TO_REDACT_HUB = {"url", "server_id"}
#: Fields of the server documents that name the host, a place in its storage,
#: one of its processes, a person or a title. Today's documents hold only a
#: few of them; the others guard against what another server version may add.
TO_REDACT_SERVER = {
    "address",
    "bucket",
    "client_ip",
    "device",
    "device_id",
    "device_name",
    "email",
    "endpoint",
    "host",
    "host_name",
    "hostname",
    "instance_id",
    "ip",
    "ip_address",
    "key_prefix",
    "machine_id",
    "mount",
    "mount_point",
    "mountpoint",
    "node",
    "node_name",
    "path",
    "paths",
    "profile_id",
    "profile_name",
    "request_origin",
    # Free text of the server, which may quote a setting.
    "restart_required_reason",
    "restart_required_reasons",
    "serial",
    "title",
    "url",
    "user_id",
    "username",
    "uuid",
}
SERVER_DOCUMENTS = ("status", "resources", "requests", "stats", "issues")
#: The technical side of a session. Who watches what is left out.
SESSION_FIELDS = (
    "media_type",
    "play_method",
    "adaptation_reasons",
    "video_decision",
    "audio_decision",
    "stream_location",
    "device_platform",
    "client_name",
    "client_version",
    "is_paused",
    "has_playback_control",
)


def _failure(coordinator: DataUpdateCoordinator[Any]) -> dict[str, Any] | None:
    """Name the error of a failed update.

    The text of the error is left out: it may hold the address of the server.
    """
    error = coordinator.last_exception
    if coordinator.last_update_success or error is None:
        return None
    if isinstance(error.__cause__, SiloError):
        error = error.__cause__
    failure: dict[str, Any] = {"type": type(error).__name__}
    if isinstance(error, SiloApiError):
        failure["status"] = error.status
        failure["code"] = error.code
    return failure


def _coordinator(coordinator: DataUpdateCoordinator[Any]) -> dict[str, Any]:
    """Tell whether a coordinator is up to date and how often it reads."""
    interval = coordinator.update_interval
    return {
        "last_update_success": coordinator.last_update_success,
        "update_interval": interval.total_seconds() if interval is not None else None,
        "failure": _failure(coordinator),
    }


def _runtime(runtime: HaSiloRuntime) -> dict[str, Any]:
    """Describe a loaded server without naming its people or its media."""
    hub = runtime.hub
    realtime = runtime.realtime
    server = runtime.server
    library = runtime.library
    libraries = runtime.libraries
    sessions = runtime.sessions.data or {}
    coordinators = {"sessions": _coordinator(runtime.sessions), "server": _coordinator(server)}
    if runtime.requests is not None:
        coordinators["requests"] = _coordinator(runtime.requests)
    if runtime.backups is not None:
        coordinators["backups"] = _coordinator(runtime.backups)
    if runtime.calendar is not None:
        coordinators["calendar"] = _coordinator(runtime.calendar)
    if runtime.insights is not None:
        coordinators["insights"] = _coordinator(runtime.insights)
    catalog: dict[str, Any] | None = None
    if library is not None:
        coordinators["library"] = _coordinator(library)
        data = library.data
        catalog = {
            "totals": dict(data.totals) if data else {},
            "latest": {kind: len(cards) for kind, cards in data.latest.items()} if data else {},
            "last_change": library.last_change.isoformat() if library.last_change else None,
        }
    return {
        "hub": async_redact_data(hub.describe(), TO_REDACT_HUB),
        "server_info": async_redact_data(hub.info, TO_REDACT_SERVER),
        "session_features": async_redact_data(hub.session_features, TO_REDACT_SERVER),
        "realtime": {
            "enabled": realtime is not None,
            "connected": runtime.realtime_connected,
            "channels": sorted(realtime.channels) if realtime is not None else [],
            "stopped": (
                realtime.stopped.value
                if realtime is not None and realtime.stopped is not None
                else None
            ),
            "sessions_live": runtime.sessions.realtime_connected,
        },
        "coordinators": coordinators,
        "counts": {
            "profiles": len(server.profiles),
            # An account's use of a device has a row of its own.
            "devices": len({device_id for _, device_id in server.devices}),
            "libraries": len(libraries),
            "sessions": len(sessions),
        },
        "directory_complete": server.directory_complete,
        "library_types": dict(Counter(item.library_type or "unknown" for item in libraries)),
        "library": catalog,
        "server": {
            name: async_redact_data(getattr(server.data, name, None), TO_REDACT_SERVER)
            for name in SERVER_DOCUMENTS
        },
        "sessions": [
            {field: getattr(session, field) for field in SESSION_FIELDS}
            for session in sessions.values()
        ],
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HaSiloConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of a config entry."""
    diagnostics: dict[str, Any] = {
        "entry": {
            "state": entry.state.value,
            "version": entry.version,
            "minor_version": entry.minor_version,
            "data": async_redact_data(dict(entry.data), TO_REDACT_ENTRY),
            "options": async_redact_data(dict(entry.options), TO_REDACT_ENTRY),
        }
    }
    # An entry that failed to load or was unloaded has no runtime data.
    runtime: HaSiloRuntime | None = getattr(entry, "runtime_data", None)
    if runtime is not None:
        diagnostics.update(_runtime(runtime))
    return diagnostics
