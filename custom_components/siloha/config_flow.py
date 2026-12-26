"""Config flow for SiloHA."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import logging
from typing import Any, Final

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_API_KEY, CONF_NAME, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .api import (
    SiloAuthError,
    SiloConnectionError,
    SiloError,
    SiloRateLimitError,
    SiloRedirectError,
    SiloUnavailableError,
)
from .const import (
    CONF_CREATE_MONITOR_KEY,
    CONF_CREATED_KEY_ID,
    CONF_SECONDARY_API_KEY,
    CONF_SERVER_ID,
    DEFAULT_NAME,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    MONITOR_KEY_LABEL,
    MONITOR_KEY_SCOPES,
    OPT_DEVICE_PLAYERS,
    OPT_PROFILE_ID,
    OPT_PROFILE_PLAYERS,
    OPT_SCAN_INTERVAL,
    USER_AGENT,
)
from .hub import Capability, SiloHub, SiloUnsupportedError, build_hub, usable_profiles

_LOGGER = logging.getLogger(__name__)

#: Form field that drops the stored second key. It is not stored itself.
CONF_REMOVE_SECONDARY_API_KEY: Final = "remove_secondary_api_key"

_KEY_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_URL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))

#: What a second key could still add.
_WANTED = (
    Capability.SESSIONS,
    Capability.CONTROL,
    Capability.EVENTS,
    Capability.CATALOG,
    Capability.SCAN,
)


async def async_probe(
    hass: HomeAssistant, url: str, keys: Sequence[str | None], verify_ssl: bool
) -> tuple[SiloHub | None, str | None]:
    """Check a server and its keys. Returns the hub, or an error key."""
    try:
        hub = await build_hub(
            async_get_clientsession(hass, verify_ssl=verify_ssl),
            url,
            keys,
            verify_ssl=verify_ssl,
            user_agent=USER_AGENT,
        )
    except ValueError:
        return None, "invalid_url"
    except SiloUnsupportedError:
        return None, "not_silo"
    except SiloAuthError:
        return None, "invalid_auth"
    except SiloRedirectError as err:
        # The form cannot name the target, so it is kept for the log.
        _LOGGER.debug("The address of the Silo server leads elsewhere: %s", err)
        return None, "redirected"
    except (SiloConnectionError, SiloUnavailableError, SiloRateLimitError) as err:
        # A server that is down or overloaded says nothing about address or key.
        _LOGGER.debug("The Silo server could not be checked: %s", err)
        return None, "cannot_connect"
    except SiloError:
        _LOGGER.exception("Unexpected answer while checking the Silo server")
        return None, "unknown"
    if not (hub.has(Capability.SESSIONS) or hub.has(Capability.CATALOG)):
        return None, "insufficient_permissions"
    return hub, None


def _clean(value: Any) -> str | None:
    """Return a pasted key without surrounding whitespace, or None."""
    return value.strip() or None if isinstance(value, str) else None


def _profile_options(profiles: list[dict[str, Any]]) -> list[SelectOptionDict]:
    return [
        SelectOptionDict(value=str(profile["id"]), label=str(profile.get("name") or profile["id"]))
        for profile in usable_profiles(profiles)
    ]


def _key_fields(entry: ConfigEntry) -> dict[Any, Any]:
    """Fields that change the keys of an existing entry."""
    fields: dict[Any, Any] = {
        vol.Optional(CONF_API_KEY): _KEY_SELECTOR,
        vol.Optional(CONF_SECONDARY_API_KEY): _KEY_SELECTOR,
    }
    if entry.data.get(CONF_SECONDARY_API_KEY):
        # An empty key field keeps the stored key, so dropping one that no
        # longer works needs a field of its own.
        fields[vol.Optional(CONF_REMOVE_SECONDARY_API_KEY, default=False)] = BooleanSelector()
    return fields


def _is_full_admin(hub: SiloHub) -> bool:
    """Whether the key is an unscoped administrator key.

    Only such a key reads the dashboard totals, and Silo gives it no live
    updates.
    """
    return hub.has(Capability.STATS) and not hub.has(Capability.EVENTS)


class SilohaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Connect Home Assistant to a Silo server."""

    VERSION = 1

    def __init__(self) -> None:
        """Start an empty flow."""
        self._data: dict[str, Any] = {}
        self._name = DEFAULT_NAME
        self._hub: SiloHub | None = None
        self._created: tuple[str, str | None] | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SilohaOptionsFlow:
        """Return the options flow."""
        return SilohaOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the server address and an API key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            verify_ssl = user_input.get(CONF_VERIFY_SSL, True)
            api_key = _clean(user_input.get(CONF_API_KEY))
            hub, error = await async_probe(self.hass, user_input[CONF_URL], [api_key], verify_ssl)
            if hub is None or api_key is None:
                errors["base"] = error or "invalid_auth"
            else:
                await self.async_set_unique_id(hub.server_id or hub.url)
                self._abort_if_unique_id_configured()
                self._hub = hub
                self._name = (user_input.get(CONF_NAME) or "").strip() or DEFAULT_NAME
                self._data = {
                    CONF_URL: hub.url,
                    CONF_API_KEY: api_key,
                    CONF_VERIFY_SSL: verify_ssl,
                    CONF_SERVER_ID: hub.server_id,
                }
                if _is_full_admin(hub):
                    return await self.async_step_monitor_key()
                if any(not hub.has(capability) for capability in _WANTED):
                    return await self.async_step_second_key()
                return await self.async_step_profile()

        schema = vol.Schema(
            {
                vol.Required(CONF_URL): _URL_SELECTOR,
                vol.Required(CONF_API_KEY): _KEY_SELECTOR,
                vol.Optional(CONF_NAME, default=DEFAULT_NAME): TextSelector(),
                vol.Optional(CONF_VERIFY_SSL, default=True): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def _async_add_second_key(self, second: str) -> str | None:
        """Probe both keys together. Returns an error key, or None."""
        combined, error = await async_probe(
            self.hass,
            self._data[CONF_URL],
            [self._data[CONF_API_KEY], second],
            self._data[CONF_VERIFY_SSL],
        )
        if combined is None:
            return error or "unknown"
        self._hub = combined
        self._data[CONF_URL] = combined.url
        self._data[CONF_SECONDARY_API_KEY] = second
        return None

    async def _async_create_monitor_key(self, hub: SiloHub) -> str | None:
        """Create the monitoring key on the server. Returns an error key, or None."""
        try:
            created = await hub.any_client.create_admin_api_key(
                MONITOR_KEY_LABEL, MONITOR_KEY_SCOPES
            )
        except (SiloConnectionError, SiloUnavailableError) as err:
            _LOGGER.warning("Silo did not confirm the new monitoring key: %s", err)
            # A redirect reached no Silo operation. After any other of these
            # errors the key may exist, and its secret is lost.
            if isinstance(err, SiloRedirectError):
                return "create_key_failed"
            return "create_key_unknown"
        except SiloError as err:
            _LOGGER.warning("Silo refused to create a monitoring key: %s", err)
            return "create_key_failed"
        key = _clean(created.get("key"))
        if key is None:
            _LOGGER.warning("Silo answered without the monitoring key it was asked to create")
            return "create_key_unknown"
        # Kept for a retry, so a failed check creates no second key.
        self._created = (key, _clean(created.get("id")))
        return None

    async def async_step_monitor_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer live updates to someone who entered a full administrator key."""
        hub = self._hub
        if hub is None:
            return await self.async_step_user()
        errors: dict[str, str] = {}
        if user_input is not None:
            second = _clean(user_input.get(CONF_SECONDARY_API_KEY))
            created_id: str | None = None
            if second is None and user_input.get(CONF_CREATE_MONITOR_KEY):
                if self._created is None and (error := await self._async_create_monitor_key(hub)):
                    errors["base"] = error
                if self._created is not None:
                    second, created_id = self._created
            if second is not None:
                error = await self._async_add_second_key(second)
                if error is not None:
                    errors["base"] = error
                elif created_id is not None:
                    self._data[CONF_CREATED_KEY_ID] = created_id
            if not errors:
                return await self.async_step_profile()

        schema = vol.Schema(
            {
                vol.Optional(CONF_SECONDARY_API_KEY): _KEY_SELECTOR,
                vol.Optional(CONF_CREATE_MONITOR_KEY, default=False): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="monitor_key",
            data_schema=schema,
            errors=errors,
            description_placeholders={"scopes": ", ".join(MONITOR_KEY_SCOPES)},
        )

    async def async_step_second_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer to add a key that covers what the first one does not."""
        if self._hub is None:
            return await self.async_step_user()
        errors: dict[str, str] = {}
        if user_input is not None:
            second = _clean(user_input.get(CONF_SECONDARY_API_KEY))
            if second is not None:
                error = await self._async_add_second_key(second)
                if error is not None:
                    errors["base"] = error
            if not errors:
                return await self.async_step_profile()
        return self.async_show_form(
            step_id="second_key",
            data_schema=vol.Schema({vol.Optional(CONF_SECONDARY_API_KEY): _KEY_SELECTOR}),
            errors=errors,
        )

    async def async_step_profile(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the profile whose library the sensors and searches show."""
        hub = self._hub
        if hub is None:
            return await self.async_step_user()
        if user_input is not None:
            return self._create(user_input.get(OPT_PROFILE_ID))
        options = _profile_options(hub.profiles)
        if not hub.has(Capability.CATALOG) or len(options) <= 1:
            return self._create(hub.profile_id)
        default = hub.profile_id
        if default not in {option["value"] for option in options}:
            default = options[0]["value"]
        schema = vol.Schema(
            {
                vol.Required(OPT_PROFILE_ID, default=default): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                )
            }
        )
        return self.async_show_form(step_id="profile", data_schema=schema)

    def _create(self, profile_id: str | None) -> ConfigFlowResult:
        options = {OPT_PROFILE_ID: profile_id} if profile_id else {}
        return self.async_create_entry(title=self._name, data=self._data, options=options)

    async def _async_check_update(
        self, entry: ConfigEntry, url: str, user_input: dict[str, Any], verify_ssl: bool
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Probe changed credentials of an existing entry.

        An empty key field keeps the stored key, unless the second one is to be
        removed. Returns the data to store, or an error key.
        """
        api_key = _clean(user_input.get(CONF_API_KEY)) or entry.data[CONF_API_KEY]
        second = _clean(user_input.get(CONF_SECONDARY_API_KEY))
        if second is None and not user_input.get(CONF_REMOVE_SECONDARY_API_KEY):
            second = entry.data.get(CONF_SECONDARY_API_KEY)
        hub, error = await async_probe(self.hass, url, [api_key, second], verify_ssl)
        if hub is None:
            return None, error or "unknown"
        if entry.data.get(CONF_SERVER_ID) and hub.server_id != entry.data[CONF_SERVER_ID]:
            return None, "wrong_server"
        return {
            CONF_URL: hub.url,
            CONF_API_KEY: api_key,
            CONF_SECONDARY_API_KEY: second,
            CONF_VERIFY_SSL: verify_ssl,
        }, None

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start again after Silo refused a key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for new keys."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            updates, error = await self._async_check_update(
                entry, entry.data[CONF_URL], user_input, entry.data.get(CONF_VERIFY_SSL, True)
            )
            if updates is None:
                errors["base"] = error or "unknown"
            else:
                return self.async_update_reload_and_abort(entry, data_updates=updates)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(_key_fields(entry)), user_input
            ),
            errors=errors,
            description_placeholders={"name": entry.title},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address or the keys of an existing server."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            updates, error = await self._async_check_update(
                entry, user_input[CONF_URL], user_input, user_input.get(CONF_VERIFY_SSL, True)
            )
            if updates is None:
                errors["base"] = error or "unknown"
            else:
                return self.async_update_reload_and_abort(entry, data_updates=updates)
        schema = vol.Schema(
            {
                vol.Required(CONF_URL): _URL_SELECTOR,
                **_key_fields(entry),
                vol.Optional(CONF_VERIFY_SSL, default=True): BooleanSelector(),
            }
        )
        suggested = user_input or {
            CONF_URL: entry.data[CONF_URL],
            CONF_VERIFY_SSL: entry.data.get(CONF_VERIFY_SSL, True),
        }
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )


class SilohaOptionsFlow(OptionsFlowWithReload):
    """Options of one Silo server. Changing them reloads the entry."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options."""
        entry = self.config_entry
        if user_input is not None:
            options = {**entry.options, **user_input}
            options[OPT_SCAN_INTERVAL] = int(options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
            return self.async_create_entry(data=options)

        current = entry.options
        fields: dict[Any, Any] = {
            vol.Optional(
                OPT_SCAN_INTERVAL,
                default=current.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_SCAN_INTERVAL,
                    max=MAX_SCAN_INTERVAL,
                    step=1,
                    unit_of_measurement="s",
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(
                OPT_PROFILE_PLAYERS, default=current.get(OPT_PROFILE_PLAYERS, True)
            ): BooleanSelector(),
            vol.Optional(
                OPT_DEVICE_PLAYERS, default=current.get(OPT_DEVICE_PLAYERS, True)
            ): BooleanSelector(),
        }
        if entry.state is ConfigEntryState.LOADED:
            hub: SiloHub = entry.runtime_data.hub
            profiles = _profile_options(hub.profiles)
            if hub.has(Capability.CATALOG) and len(profiles) > 1:
                selected = current.get(OPT_PROFILE_ID, hub.profile_id)
                if selected not in {option["value"] for option in profiles}:
                    selected = profiles[0]["value"]
                fields[vol.Optional(OPT_PROFILE_ID, default=selected)] = SelectSelector(
                    SelectSelectorConfig(options=profiles, mode=SelectSelectorMode.DROPDOWN)
                )
        return self.async_show_form(step_id="init", data_schema=vol.Schema(fields))
