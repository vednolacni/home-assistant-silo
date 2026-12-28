"""Buttons that start work on the server: library scans and a backup.

One button scans every library, and each library has one of its own.
"""

from __future__ import annotations

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, ButtonEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
    UnknownUser,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import slugify

from .admin_data import SiloBackupsCoordinator
from .api import SiloConflictError, SiloError
from .backups import refused_as_busy
from .const import DOMAIN
from .coordinator import SilomaticConfigEntry, SiloServerCoordinator
from .entity import SilomaticEntity, object_prefix, server_identifier
from .hub import Capability
from .models import SiloLibrary
from .services import _request_error, async_scan_libraries

PARALLEL_UPDATES = 0

KEY_SCAN_LIBRARIES = "scan_libraries"
KEY_SCAN_LIBRARY = "scan_library"
KEY_BACKUP_NOW = "backup_now"


def _library_unique_id(entry: SilomaticConfigEntry, library_id: str) -> str:
    return f"{server_identifier(entry)}_{KEY_SCAN_LIBRARY}_{library_id}"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SilomaticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the backup button and the scan buttons, those as libraries appear."""
    runtime = entry.runtime_data
    if runtime.backups is not None:
        async_add_entities([SiloBackupButton(runtime.backups, entry)])
    if not runtime.hub.has(Capability.SCAN):
        return

    listed = runtime.server.directory.library_ids
    if runtime.hub.has(Capability.LIBRARIES) and listed:
        # Only a list that was read says which libraries are gone. An empty
        # one means that the libraries are not known. One that is only switched
        # off keeps its button, with the name and the area somebody gave it.
        prefix = _library_unique_id(entry, "")
        current = {_library_unique_id(entry, library_id) for library_id in listed}
        registry = er.async_get(hass)
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
            if (
                entity.domain == BUTTON_DOMAIN
                and entity.unique_id.startswith(prefix)
                and entity.unique_id not in current
            ):
                registry.async_remove(entity.entity_id)

    known: set[str] = set()

    @callback
    def add_library_buttons() -> None:
        """Add a button for each library that has none yet."""
        new: list[SiloLibraryScanButton] = []
        for library in runtime.libraries:
            if library.library_id and library.library_id not in known:
                known.add(library.library_id)
                new.append(SiloLibraryScanButton(entry, library))
        if new:
            async_add_entities(new)

    async_add_entities([SiloScanLibrariesButton(entry)])
    add_library_buttons()
    entry.async_on_unload(runtime.server.async_add_directory_listener(add_library_buttons))
    if runtime.library is not None:
        # Without the administrator's list the libraries are the ones the
        # acting profile sees, and those arrive with the library coordinator.
        entry.async_on_unload(runtime.library.async_add_listener(add_library_buttons))


class SiloAdminButton(ButtonEntity):
    """A button that puts the server to work. Only administrators and automations may."""

    async def async_press(self) -> None:
        """Start the work, unless somebody asks who may not.

        Home Assistant checks no more than that a user may control the entity.
        It hands the context of the call to the entity right before the press,
        and a call without a user comes from an automation.
        """
        context = self._context
        if context is not None and context.user_id:
            user = await self.hass.auth.async_get_user(context.user_id)
            if user is None:
                raise UnknownUser(context=context, entity_id=self.entity_id)
            if not user.is_admin:
                raise Unauthorized(context=context, entity_id=self.entity_id)
        await self.async_start_work()

    async def async_start_work(self) -> None:
        """Do what the button is for."""
        raise NotImplementedError


class SiloBackupButton(SilomaticEntity[SiloBackupsCoordinator], SiloAdminButton):
    """Start a backup of the server."""

    def __init__(self, coordinator: SiloBackupsCoordinator, entry: SilomaticConfigEntry) -> None:
        """Create the button under the server device."""
        super().__init__(coordinator, entry, KEY_BACKUP_NOW, BUTTON_DOMAIN)

    async def async_start_work(self) -> None:
        """Start a backup and follow it more closely until it is done."""
        try:
            await self.coordinator.async_start_backup()
        except SiloConflictError as err:
            # The report tells why, and shows what is running.
            await self.coordinator.async_refresh()
            if refused_as_busy(err.code, self.coordinator.data or {}):
                key = "backup_running"
            else:
                key = "backup_refused"
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=key,
                translation_placeholders={"error": str(err)},
            ) from err
        except SiloError as err:
            raise _request_error(err) from err


class SiloScanLibrariesButton(SilomaticEntity[SiloServerCoordinator], SiloAdminButton):
    """Start a scan of every library of the server."""

    def __init__(self, entry: SilomaticConfigEntry) -> None:
        """Create the button under the server device."""
        super().__init__(entry.runtime_data.server, entry, KEY_SCAN_LIBRARIES, BUTTON_DOMAIN)

    async def async_start_work(self) -> None:
        """Queue a scan of each library the server reported."""
        libraries = list(self.runtime.libraries)
        if not libraries:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_libraries")
        await async_scan_libraries(self._entry, libraries)


class SiloLibraryScanButton(SilomaticEntity[SiloServerCoordinator], SiloAdminButton):
    """Start a scan of one library."""

    def __init__(self, entry: SilomaticConfigEntry, library: SiloLibrary) -> None:
        """Create the button of one library under the server device."""
        super().__init__(entry.runtime_data.server, entry, KEY_SCAN_LIBRARY, BUTTON_DOMAIN)
        self._library = library
        self._attr_unique_id = _library_unique_id(entry, library.library_id)
        self._attr_translation_placeholders = {"library": library.name}
        # The actions take a library id, and this is where a user finds it.
        attributes = {"library_id": library.library_id}
        if library.library_type:
            attributes["library_type"] = library.library_type
        self._attr_extra_state_attributes = attributes
        slug = slugify(library.name) or slugify(library.library_id) or "library"
        self.entity_id = f"{BUTTON_DOMAIN}.{object_prefix(entry)}_{KEY_SCAN_LIBRARY}_{slug}"

    @property
    def available(self) -> bool:
        """Whether the server answers and still has the library."""
        libraries = self.runtime.libraries
        # An empty list means that the libraries are not known, not that
        # there are none.
        listed = not libraries or any(
            library.library_id == self._library.library_id for library in libraries
        )
        return super().available and listed

    async def async_start_work(self) -> None:
        """Queue a scan of this library."""
        await async_scan_libraries(self._entry, [self._library])
