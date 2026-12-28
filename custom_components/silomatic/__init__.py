"""Silomatic: a Home Assistant integration for the Silo media server."""

from __future__ import annotations

import logging
import time
from typing import Final

from homeassistant.const import CONF_API_KEY, CONF_URL, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .admin_data import async_setup_admin_data
from .api import SiloAuthError, SiloClient, SiloError, SiloNotFoundError, SiloRedirectError
from .const import (
    CONF_CREATED_KEY_ID,
    CONF_SECONDARY_API_KEY,
    DOMAIN,
    OPT_PROFILE_ID,
    USER_AGENT,
)
from .coordinator import (
    SiloLibraryCoordinator,
    SilomaticConfigEntry,
    SilomaticEventBus,
    SilomaticRuntime,
    SiloServerCoordinator,
    SiloSessionsCoordinator,
)
from .dashboard import async_register_cards
from .entity import async_ensure_server_device
from .hub import Capability, SiloHub, SiloUnsupportedError, build_hub
from .realtime import RealtimeStop, SiloRealtime
from .request_services import async_setup_request_services
from .services import async_setup_services
from .viewing_data import async_setup_viewing_data

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.EVENT,
    Platform.MEDIA_PLAYER,
    Platform.NOTIFY,
    Platform.SENSOR,
]

#: Shortest time in seconds between two reloads after a change of access. A
#: server that keeps refusing a key would otherwise reload its entry in a loop.
ACCESS_RELOAD_INTERVAL: Final = 300.0
_DATA_ACCESS_RELOADS: Final = "access_reloads"

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's actions and serve its dashboard cards."""
    async_setup_services(hass)
    async_setup_request_services(hass)
    await async_register_cards(hass)
    if hass.http is not None:
        # Needs the web server, which Home Assistant can run without.
        from .library_api import async_register_library_api

        async_register_library_api(hass)
    return True


async def _async_connect(hass: HomeAssistant, entry: SilomaticConfigEntry) -> SiloHub:
    """Check the server and what the keys can do, or say why setup has to wait."""
    verify_ssl = entry.data.get(CONF_VERIFY_SSL, True)
    url = entry.data[CONF_URL]
    try:
        hub = await build_hub(
            async_get_clientsession(hass, verify_ssl=verify_ssl),
            url,
            [entry.data[CONF_API_KEY], entry.data.get(CONF_SECONDARY_API_KEY)],
            verify_ssl=verify_ssl,
            preferred_profile=entry.options.get(OPT_PROFILE_ID),
            user_agent=USER_AGENT,
        )
    except SiloAuthError as err:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN,
            translation_key="setup_invalid_auth",
            translation_placeholders={"error": str(err)},
        ) from err
    except (SiloError, ValueError) as err:
        if isinstance(err, SiloRedirectError):
            key = "setup_redirected"
        elif isinstance(err, SiloUnsupportedError):
            key = "setup_not_silo"
        elif isinstance(err, SiloError):
            key = "setup_cannot_connect"
        else:
            key = "setup_invalid_url"
        # Home Assistant writes the text of this error to its log, which people
        # post when they ask for help. So the address stays out of it.
        _LOGGER.debug("Setting up the Silo server at %s failed: %s", url, err)
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders={"error": str(err)},
        ) from err
    if not (hub.has(Capability.SESSIONS) or hub.has(Capability.CATALOG)):
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="setup_insufficient_permissions"
        )
    if hub.url != url:
        # The server moved to https. Going there at once from now on spares the
        # detour, and removing the entry reaches the server, too.
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_URL: hub.url})
    return hub


@callback
def _async_reload_for_access(hass: HomeAssistant, entry: SilomaticConfigEntry) -> None:
    """Probe the keys again after the server changed what they may do."""
    reloads: dict[str, float] = hass.data.setdefault(DOMAIN, {}).setdefault(
        _DATA_ACCESS_RELOADS, {}
    )
    now = time.monotonic()
    last = reloads.get(entry.entry_id)
    if last is not None and now - last < ACCESS_RELOAD_INTERVAL:
        _LOGGER.warning(
            "Silo changed the access of an API key of %s again, shortly after the last "
            "reload. Reload the integration if something is missing",
            entry.title,
        )
        return
    reloads[entry.entry_id] = now
    _LOGGER.info("Silo changed the access of an API key; reloading %s", entry.title)
    hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: SilomaticConfigEntry) -> bool:
    """Set up one Silo server."""
    hub = await _async_connect(hass, entry)

    events = SilomaticEventBus(hass, entry.entry_id)
    sessions = SiloSessionsCoordinator(hass, entry, hub, events)
    server = SiloServerCoordinator(hass, entry, hub)
    library = (
        SiloLibraryCoordinator(hass, entry, hub, events) if hub.has(Capability.CATALOG) else None
    )
    await sessions.async_config_entry_first_refresh()
    await server.async_config_entry_first_refresh()
    if library is not None:
        await library.async_config_entry_first_refresh()
        entry.async_on_unload(library.async_cancel_flush)

    runtime = SilomaticRuntime(
        hub=hub, events=events, sessions=sessions, server=server, library=library
    )
    entry.runtime_data = runtime
    entry.async_on_unload(runtime.async_close)
    await async_setup_admin_data(hass, entry)
    await async_setup_viewing_data(hass, entry)

    channels = ["sessions"] if sessions.enabled else []
    if library is not None:
        channels.append("catalog")
    if hub.has(Capability.EVENTS) and channels:

        @callback
        def realtime_stopped(reason: RealtimeStop) -> None:
            if reason is RealtimeStop.CREDENTIAL:
                entry.async_start_reauth(hass)
                return
            if reason is RealtimeStop.FORBIDDEN:
                _async_reload_for_access(hass, entry)
                return
            _LOGGER.warning(
                "Silo does not give this API key live updates, so %s keeps polling. "
                "Live updates need a key with the admin:monitor:read scope",
                entry.title,
            )

        @callback
        def access_changed() -> None:
            _async_reload_for_access(hass, entry)

        runtime.realtime = SiloRealtime(
            hub.client(Capability.EVENTS),
            channels,
            on_frame=runtime.async_handle_frame,
            on_state=runtime.async_handle_realtime_state,
            on_stopped=realtime_stopped,
            on_access_changed=access_changed,
        )
        entry.async_create_background_task(
            hass, runtime.realtime.run(), name=f"{DOMAIN} events socket"
        )

    # Playback devices hang below the server device, so it has to exist first.
    async_ensure_server_device(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SilomaticConfigEntry) -> bool:
    """Unload one Silo server. Its background tasks end with the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: SilomaticConfigEntry) -> None:
    """Delete the monitoring key the integration created on the server, if any."""
    hass.data.get(DOMAIN, {}).get(_DATA_ACCESS_RELOADS, {}).pop(entry.entry_id, None)
    key_id = entry.data.get(CONF_CREATED_KEY_ID)
    if not key_id:
        return
    verify_ssl = entry.data.get(CONF_VERIFY_SSL, True)
    try:
        # The first key is the administrator key that created it.
        client = SiloClient(
            async_get_clientsession(hass, verify_ssl=verify_ssl),
            entry.data[CONF_URL],
            entry.data[CONF_API_KEY],
            verify_ssl=verify_ssl,
            user_agent=USER_AGENT,
        )
        await client.delete_admin_api_key(key_id)
    except SiloNotFoundError:
        # Somebody deleted it already, which is what was wanted.
        _LOGGER.debug("The API key that Silomatic created on %s is gone already", entry.title)
    except (SiloError, ValueError) as err:
        _LOGGER.warning(
            "The API key that Silomatic created on %s could not be deleted (%s). "
            "Delete it in Silo's API key settings",
            entry.title,
            err,
        )


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: SilomaticConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removing a playback device, but not the server itself."""
    server_identifier = (DOMAIN, entry.unique_id or entry.entry_id)
    return server_identifier not in device_entry.identifiers
