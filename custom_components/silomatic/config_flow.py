"""Config flow for Silomatic."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import logging
from typing import Any, Final

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import (
    CONF_ADDRESS,
    CONF_API_KEY,
    CONF_HOST,
    CONF_NAME,
    CONF_URL,
    CONF_VERIFY_SSL,
    Platform,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntityFilterSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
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
    SiloClient,
    SiloConnectionError,
    SiloError,
    SiloNotFoundError,
    SiloPermissionError,
    SiloRateLimitError,
    SiloRedirectError,
    SiloUnavailableError,
    normalize_url,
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
    OPT_CALENDAR_PROFILES,
    OPT_DASHBOARD_PROFILES,
    OPT_DEVICE_PLAYERS,
    OPT_KNOWN,
    OPT_PROFILE_ID,
    OPT_PROFILE_PLAYERS,
    OPT_PUBLIC_URL,
    OPT_SCAN_INTERVAL,
    USER_AGENT,
)
from .coordinator import SilomaticConfigEntry
from .hub import Capability, SiloHub, SiloUnsupportedError, build_hub, usable_profiles
from .launch import (
    INTEGRATIONS,
    ROKU,
    Launcher,
    is_app_id,
    is_tv,
    read_launchers,
    store_launcher,
    suggest_host,
)
from .players import KnownDevice, async_known_devices
from .shelf import choice_record, protected_profiles

_LOGGER = logging.getLogger(__name__)

#: Form field that drops the stored second key. It is not stored itself.
CONF_REMOVE_SECONDARY_API_KEY: Final = "remove_secondary_api_key"
#: Fields of the forms that pair a TV. They end up in ``OPT_LAUNCHERS``.
CONF_DEVICE: Final = "device"
CONF_LAUNCHER: Final = "launcher"
CONF_APP_ID: Final = "app_id"

_KEY_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_URL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))
_LAUNCHER_SELECTOR = EntitySelector(
    EntitySelectorConfig(
        filter=[
            EntityFilterSelectorConfig(integration=integration, domain=Platform.MEDIA_PLAYER)
            for integration in INTEGRATIONS
        ]
    )
)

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
        # Neither the form nor the error names the target. The client logged it.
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


@dataclass(frozen=True, slots=True)
class _CreatedKey:
    """A key this flow created on the server."""

    #: Reaches the server as the administrator who created the key.
    client: SiloClient
    secret: str
    key_id: str | None


async def _async_delete_key(clients: Sequence[SiloClient], key_id: str | None) -> bool:
    """Delete a key that Silomatic created, as the first client that may do it.

    A failure is logged once and is no error: whatever the user was doing does
    not depend on it. The log names the label the key has in Silo, never the key.
    """
    problem: SiloError | str = "Silo did not tell its ID"
    for client in clients if key_id is not None else ():
        try:
            await client.delete_admin_api_key(key_id)
        except SiloNotFoundError:
            _LOGGER.debug("An API key that Silomatic created is gone already")
        except (SiloAuthError, SiloPermissionError) as err:
            problem = err
            continue
        except SiloError as err:
            problem = err
            break
        return True
    _LOGGER.warning(
        "An API key that Silomatic created and does not use could not be deleted (%s). "
        'Delete it in Silo\'s API key settings, where it is called "%s"',
        problem,
        MONITOR_KEY_LABEL,
    )
    return False


async def _async_delete_replaced_key(
    hass: HomeAssistant, entry: ConfigEntry, clients: Sequence[SiloClient], key_id: str
) -> None:
    """Delete the created key of an entry that now works without it."""
    # The entry is being reloaded. Its old events socket still uses the key and
    # would take the loss for a reason to ask the user for new keys.
    async with entry.setup_lock:
        pass
    if not await _async_delete_key(clients, key_id):
        # The id stays, so removing the entry tries again.
        return
    if (
        hass.config_entries.async_get_entry(entry.entry_id) is not None
        and entry.data.get(CONF_CREATED_KEY_ID) == key_id
    ):
        hass.config_entries.async_update_entry(
            entry,
            data={key: value for key, value in entry.data.items() if key != CONF_CREATED_KEY_ID},
        )


def _profile_options(profiles: list[dict[str, Any]]) -> list[SelectOptionDict]:
    return [
        SelectOptionDict(value=str(profile["id"]), label=str(profile.get("name") or profile["id"]))
        for profile in usable_profiles(profiles)
    ]


@dataclass(frozen=True, slots=True)
class _Household:
    """The profiles of one account, as a form shows them."""

    account: str
    rows: list[dict[str, Any]]
    #: Ids of those that a PIN protects in Silo.
    protected: set[str]
    #: Ids of those that are released right now.
    released: set[str]

    def field(self, option: str) -> dict[Any, Any]:
        """The field that releases profiles. Those released now are ticked."""
        rows = _profile_options(self.rows)
        ticked = [row["value"] for row in rows if row["value"] in self.released]
        marked = [
            SelectOptionDict(
                value=row["value"],
                label=f"{row['label']} (PIN)" if row["value"] in self.protected else row["label"],
            )
            for row in rows
        ]
        return {
            vol.Optional(option, default=ticked): SelectSelector(
                SelectSelectorConfig(options=marked, multiple=True, mode=SelectSelectorMode.LIST)
            )
        }


async def _async_households(entry: SilomaticConfigEntry) -> dict[str, _Household]:
    """The profiles to release, by the option that holds the choice.

    They are read now, and by the parts that show them, so that a form ticks
    exactly the profiles that these parts show.
    """
    runtime = entry.runtime_data
    hub = runtime.hub
    found: dict[str, _Household] = {}
    if runtime.reader is not None and hub.has(Capability.CATALOG):
        first = hub.profiles
        latest = await runtime.reader.latest_profiles(fresh=True)
        found[OPT_DASHBOARD_PROFILES] = _Household(
            hub.access(Capability.CATALOG).account_id,
            first if latest is None else latest,
            protected_profiles(first, latest),
            await runtime.reader.released(entry.options),
        )
    if runtime.calendar is not None and hub.calendar_is_elsewhere:
        calendar = runtime.calendar
        try:
            await calendar.async_read_profiles()
        except SiloAuthError as err:
            _LOGGER.debug("Reading the Silo profiles failed: %s", err)
        first, latest = calendar.profiles, calendar.latest_profiles
        found[OPT_CALENDAR_PROFILES] = _Household(
            calendar.user_id,
            first if latest is None else latest,
            protected_profiles(first, latest),
            calendar.released,
        )
    return found


def _tv_options(
    devices: Sequence[KnownDevice], launchers: Mapping[str, Launcher]
) -> list[SelectOptionDict]:
    """The playback devices, TVs first, with what each is paired with already."""
    found = {device.device_id: device for device in devices}
    # A device that was removed keeps its pairing until somebody clears it.
    gone = [KnownDevice(key, key, None) for key in launchers if key not in found]
    ordered = sorted(devices, key=lambda device: not is_tv(device.platform))
    return [
        SelectOptionDict(
            value=device.device_id,
            label=f"{device.name} → {launchers[device.device_id].entity_id}"
            if device.device_id in launchers
            else device.name,
        )
        for device in [*ordered, *gone]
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


class SilomaticConfigFlow(ConfigFlow, domain=DOMAIN):
    """Connect Home Assistant to a Silo server."""

    VERSION = 1

    def __init__(self) -> None:
        """Start an empty flow."""
        self._data: dict[str, Any] = {}
        self._name = DEFAULT_NAME
        self._hub: SiloHub | None = None
        self._created: _CreatedKey | None = None
        self._removed = False

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SilomaticOptionsFlow:
        """Return the options flow."""
        return SilomaticOptionsFlow()

    @callback
    def async_remove(self) -> None:
        """Clean up when the flow is over, whichever way it ended."""
        self._removed = True
        self._async_discard_created_key()

    @callback
    def _async_discard_created_key(self) -> None:
        """Delete the key this flow created, unless an entry uses it.

        That covers a closed form, an aborted flow, and a key that was pasted
        in place of the created one.
        """
        created = self._created
        if created is None or any(
            created.secret == entry.data.get(CONF_SECONDARY_API_KEY)
            for entry in self.hass.config_entries.async_entries(DOMAIN)
        ):
            return
        self._created = None
        self.hass.async_create_task(
            _async_delete_key([created.client], created.key_id),
            name=f"{DOMAIN} delete unused key",
        )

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
        if self._removed:
            # Closed meanwhile, and a created key is being deleted already.
            return "unknown"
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
        self._created = _CreatedKey(hub.any_client, key, _clean(created.get("id")))
        if self._removed:
            # The form was closed while the server was still at it.
            self._async_discard_created_key()
            return "create_key_failed"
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
                    second, created_id = self._created.secret, self._created.key_id
            if second is not None:
                error = await self._async_add_second_key(second)
                if error is not None:
                    errors["base"] = error
                elif created_id is not None:
                    self._data[CONF_CREATED_KEY_ID] = created_id
            if not errors:
                if self.source == SOURCE_RECONFIGURE:
                    return self._async_store(self._get_reconfigure_entry(), self._data)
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
        """Probe changed credentials of an existing entry, and keep the hub.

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
        self._hub = hub
        return {
            CONF_URL: hub.url,
            CONF_API_KEY: api_key,
            CONF_SECONDARY_API_KEY: second,
            CONF_VERIFY_SSL: verify_ssl,
        }, None

    @callback
    def _async_store(self, entry: ConfigEntry, updates: dict[str, Any]) -> ConfigFlowResult:
        """Store checked credentials, reload, and delete a created key that lost its use."""
        old = dict(entry.data)
        result = self.async_update_reload_and_abort(entry, data_updates=updates)
        key_id = old.get(CONF_CREATED_KEY_ID)
        second = old.get(CONF_SECONDARY_API_KEY)
        still_used = bool(second) and second in (
            updates[CONF_API_KEY],
            updates.get(CONF_SECONDARY_API_KEY),
        )
        if not key_id or still_used or key_id == updates.get(CONF_CREATED_KEY_ID):
            return result
        if not old.get(CONF_SERVER_ID) and updates[CONF_URL] != old[CONF_URL]:
            # Nothing proves that this is the same server, and on another one
            # the id may be that of somebody's key.
            return result
        verify_ssl = updates[CONF_VERIFY_SSL]
        clients = [
            SiloClient(
                async_get_clientsession(self.hass, verify_ssl=verify_ssl),
                updates[CONF_URL],
                key,
                verify_ssl=verify_ssl,
                user_agent=USER_AGENT,
            )
            # The new first key need not be an administrator's. The old one was.
            for key in dict.fromkeys((updates[CONF_API_KEY], old[CONF_API_KEY]))
        ]
        self.hass.async_create_task(
            _async_delete_replaced_key(self.hass, entry, clients, key_id),
            name=f"{DOMAIN} delete replaced key",
        )
        return result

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
                return self._async_store(entry, updates)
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
                if (
                    self._hub is not None
                    and _is_full_admin(self._hub)
                    and updates[CONF_SECONDARY_API_KEY] is None
                    and not user_input.get(CONF_REMOVE_SECONDARY_API_KEY)
                ):
                    # The same offer as in the first setup.
                    self._data = updates
                    return await self.async_step_monitor_key()
                return self._async_store(entry, updates)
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


class SilomaticOptionsFlow(OptionsFlowWithReload):
    """Options of one Silo server. Changing them reloads the entry."""

    #: The playback device being paired, and what it is paired with.
    _device: KnownDevice
    _launcher_id: str

    def __init__(self) -> None:
        """Start before any form is shown."""
        #: What the general form said about the profiles.
        self._households: dict[str, _Household] = {}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user choose what to set up."""
        return self.async_show_menu(step_id="init", menu_options=["general", "tv"])

    async def async_step_general(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options of the server."""
        entry = self.config_entry
        errors: dict[str, str] = {}
        if user_input is not None:
            options = {**entry.options, **user_input}
            options[OPT_SCAN_INTERVAL] = int(options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
            # The frontend leaves an emptied field out, which removes the option.
            options.pop(OPT_PUBLIC_URL, None)
            if public_url := _clean(user_input.get(OPT_PUBLIC_URL)):
                try:
                    options[OPT_PUBLIC_URL] = normalize_url(public_url)
                except ValueError:
                    errors[OPT_PUBLIC_URL] = "invalid_url"
            for option, known in OPT_KNOWN.items():
                if option not in options:
                    options.pop(known, None)
                elif option in user_input and option in self._households:
                    shown = self._households[option]
                    options[known] = choice_record(
                        shown.account, user_input[option], shown.protected
                    )
            if not errors:
                return self.async_create_entry(data=options)

        schema = vol.Schema(await self._async_fields())
        return self.async_show_form(
            step_id="general",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or {OPT_PUBLIC_URL: entry.options.get(OPT_PUBLIC_URL, "")}
            ),
            errors=errors,
        )

    async def _async_fields(self) -> dict[Any, Any]:
        """Fields of the form. Those about profiles need a loaded entry."""
        entry = self.config_entry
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
            self._households = await _async_households(entry)
            for option, household in self._households.items():
                fields.update(household.field(option))
        fields[vol.Optional(OPT_PUBLIC_URL)] = _URL_SELECTOR
        return fields

    # ------------------------------------------------------------ play on a TV

    async def async_step_tv(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask on which playback device titles should be started."""
        entry = self.config_entry
        devices = async_known_devices(self.hass, entry)
        options = _tv_options(devices, read_launchers(entry.options))
        if not options:
            return self.async_abort(reason="no_devices")
        if user_input is not None:
            chosen = user_input[CONF_DEVICE]
            self._device = next(
                (device for device in devices if device.device_id == chosen),
                KnownDevice(chosen, chosen, None),
            )
            return await self.async_step_launcher()
        return self.async_show_form(
            step_id="tv",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICE): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
            last_step=False,
        )

    async def async_step_launcher(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask what controls that TV in Home Assistant."""
        errors: dict[str, str] = {}
        stored = read_launchers(self.config_entry.options).get(self._device.device_id)
        if user_input is not None:
            chosen = user_input.get(CONF_LAUNCHER)
            if not chosen:
                # The frontend leaves an emptied field out, which ends the pairing.
                return self._async_store_launcher(None)
            # The selector filters only what it offers, not what is sent.
            entity = er.async_get(self.hass).async_get(chosen)
            if (
                entity is None
                or entity.domain != Platform.MEDIA_PLAYER
                or entity.platform not in INTEGRATIONS
            ):
                errors[CONF_LAUNCHER] = "invalid_launcher"
            else:
                self._launcher_id = entity.entity_id
                if entity.platform == ROKU:
                    return await self.async_step_roku_app()
                return self._async_store_launcher(Launcher(entity.entity_id))
        suggested = stored.entity_id if stored else self._suggest_launcher()
        return self.async_show_form(
            step_id="launcher",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Optional(CONF_LAUNCHER): _LAUNCHER_SELECTOR}),
                user_input or {CONF_LAUNCHER: suggested},
            ),
            errors=errors,
            description_placeholders={"device": self._device.name},
        )

    async def async_step_roku_app(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the id of Silo's app, which differs between installations."""
        errors: dict[str, str] = {}
        if user_input is not None:
            app_id = _clean(user_input[CONF_APP_ID])
            if is_app_id(app_id):
                return self._async_store_launcher(Launcher(self._launcher_id, app_id))
            errors[CONF_APP_ID] = "invalid_app_id"
        stored = read_launchers(self.config_entry.options).get(self._device.device_id)
        known = stored.app_id if stored and stored.entity_id == self._launcher_id else None
        return self.async_show_form(
            step_id="roku_app",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_APP_ID): TextSelector()}),
                user_input or {CONF_APP_ID: known or ""},
            ),
            errors=errors,
            description_placeholders={"device": self._device.name},
        )

    @callback
    def _async_store_launcher(self, launcher: Launcher | None) -> ConfigFlowResult:
        return self.async_create_entry(
            data=store_launcher(self.config_entry.options, self._device.device_id, launcher)
        )

    @callback
    def _suggest_launcher(self) -> str | None:
        """The entity of the one TV at the address where the device played last.

        Only an offer: the address may be that of a proxy, or somebody else's
        by now.
        """
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return None
        address = self.config_entry.runtime_data.device_addresses.get(self._device.device_id)
        hosts = [
            (entry.entry_id, entry.data.get(CONF_HOST) or entry.data.get(CONF_ADDRESS))
            for integration in INTEGRATIONS
            for entry in self.hass.config_entries.async_entries(integration)
        ]
        entry_id = suggest_host(address, hosts)
        if entry_id is None:
            return None
        players = [
            entity.entity_id
            for entity in er.async_entries_for_config_entry(er.async_get(self.hass), entry_id)
            if entity.domain == Platform.MEDIA_PLAYER and entity.disabled_by is None
        ]
        return players[0] if len(players) == 1 else None
