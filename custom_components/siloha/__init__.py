"""SiloHA: a Home Assistant integration for the Silo media server."""

from __future__ import annotations

import logging

from homeassistant.const import CONF_API_KEY, CONF_URL, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import SiloAuthError, SiloClient, SiloError
from .const import (
    CONF_CREATED_KEY_ID,
    CONF_SECONDARY_API_KEY,
    DOMAIN,
    OPT_PROFILE_ID,
    USER_AGENT,
)
from .coordinator import (
    SilohaConfigEntry,
    SilohaEventBus,
    SilohaRuntime,
    SiloLibraryCoordinator,
    SiloServerCoordinator,
    SiloSessionsCoordinator,
)
from .entity import server_device_info
from .hub import Capability, build_hub
from .realtime import RealtimeStop, SiloRealtime
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.MEDIA_PLAYER,
    Platform.SENSOR,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SilohaConfigEntry) -> bool:
    """Set up one Silo server."""
    verify_ssl = entry.data.get(CONF_VERIFY_SSL, True)
    session = async_get_clientsession(hass, verify_ssl=verify_ssl)
    try:
        hub = await build_hub(
            session,
            entry.data[CONF_URL],
            [entry.data[CONF_API_KEY], entry.data.get(CONF_SECONDARY_API_KEY)],
            verify_ssl=verify_ssl,
            preferred_profile=entry.options.get(OPT_PROFILE_ID),
            user_agent=USER_AGENT,
        )
    except SiloAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except (SiloError, ValueError) as err:
        raise ConfigEntryNotReady(str(err)) from err
    if not (hub.has(Capability.SESSIONS) or hub.has(Capability.CATALOG)):
        raise ConfigEntryAuthFailed(
            "The API key grants neither session monitoring nor catalog access"
        )

    events = SilohaEventBus(hass, entry.entry_id)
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

    runtime = SilohaRuntime(
        hub=hub, events=events, sessions=sessions, server=server, library=library
    )
    entry.runtime_data = runtime

    channels = ["sessions"] if sessions.enabled else []
    if library is not None:
        channels.append("catalog")
    if hub.has(Capability.EVENTS) and channels:

        @callback
        def realtime_stopped(reason: RealtimeStop) -> None:
            if reason is RealtimeStop.CREDENTIAL:
                entry.async_start_reauth(hass)
                return
            _LOGGER.warning(
                "Silo does not give this API key live updates, so %s keeps polling. "
                "Live updates need a key with the admin:monitor:read scope",
                entry.title,
            )

        runtime.realtime = SiloRealtime(
            hub.client(Capability.EVENTS),
            channels,
            on_frame=runtime.async_handle_frame,
            on_state=runtime.async_handle_realtime_state,
            on_stopped=realtime_stopped,
        )
        entry.async_create_background_task(
            hass, runtime.realtime.run(), name=f"{DOMAIN} events socket"
        )

    # Playback devices hang below the server device, so it has to exist first.
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **server_device_info(entry)
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SilohaConfigEntry) -> bool:
    """Unload one Silo server. Its background tasks end with the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: SilohaConfigEntry) -> None:
    """Delete the monitoring key the integration created on the server, if any."""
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
    except (SiloError, ValueError) as err:
        _LOGGER.warning(
            "The API key that SiloHA created on %s could not be deleted (%s). "
            "Delete it in Silo's API key settings",
            entry.title,
            err,
        )


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: SilohaConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removing a playback device, but not the server itself."""
    server_identifier = (DOMAIN, entry.unique_id or entry.entry_id)
    return server_identifier not in device_entry.identifiers
