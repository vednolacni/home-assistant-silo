"""Buttons that start a library scan: one for every library and one per library."""

from __future__ import annotations

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, ButtonEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import slugify

from .const import DOMAIN
from .coordinator import SilohaConfigEntry, SiloServerCoordinator
from .entity import SilohaEntity, object_prefix, server_identifier
from .hub import Capability
from .models import SiloLibrary
from .services import async_scan_libraries

PARALLEL_UPDATES = 0

KEY_SCAN_LIBRARIES = "scan_libraries"
KEY_SCAN_LIBRARY = "scan_library"


def _library_unique_id(entry: SilohaConfigEntry, library_id: str) -> str:
    return f"{server_identifier(entry)}_{KEY_SCAN_LIBRARY}_{library_id}"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SilohaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the scan buttons and keep creating them as libraries appear."""
    runtime = entry.runtime_data
    if not runtime.hub.has(Capability.SCAN):
        return

    if runtime.hub.has(Capability.LIBRARIES) and runtime.server.libraries:
        # Only a list that was read says which libraries are gone. An empty
        # one means that the libraries are not known.
        prefix = _library_unique_id(entry, "")
        current = {
            _library_unique_id(entry, library.library_id) for library in runtime.server.libraries
        }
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


class SiloScanLibrariesButton(SilohaEntity[SiloServerCoordinator], ButtonEntity):
    """Start a scan of every library of the server."""

    def __init__(self, entry: SilohaConfigEntry) -> None:
        """Create the button under the server device."""
        super().__init__(entry.runtime_data.server, entry, KEY_SCAN_LIBRARIES, BUTTON_DOMAIN)

    async def async_press(self) -> None:
        """Queue a scan of each library the server reported."""
        libraries = list(self.runtime.libraries)
        if not libraries:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_libraries")
        await async_scan_libraries(self._entry, libraries)


class SiloLibraryScanButton(SilohaEntity[SiloServerCoordinator], ButtonEntity):
    """Start a scan of one library."""

    def __init__(self, entry: SilohaConfigEntry, library: SiloLibrary) -> None:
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

    async def async_press(self) -> None:
        """Queue a scan of this library."""
        await async_scan_libraries(self._entry, [self._library])
