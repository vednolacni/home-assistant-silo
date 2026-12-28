"""Actions of the integration.

Two actions work on a media player: a message on the screen that is playing
and the end of its session. The others address a server: they scan libraries
and refresh their metadata, change what a profile has watched or marked as a
favorite, and read the catalog. All of them are registered once, from
``async_setup``, so they exist even while no config entry is loaded.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
import re
from typing import TYPE_CHECKING, Any

from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import (
    async_get_config_entry,
    async_register_admin_service,
    async_register_platform_entity_service,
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
    SiloUnavailableError,
)
from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_CONTENT_ID,
    ATTR_FAVORITE,
    ATTR_LIBRARY_ID,
    ATTR_LIBRARY_TYPE,
    ATTR_LIMIT,
    ATTR_MEDIA_TYPE,
    ATTR_MESSAGE,
    ATTR_MODE,
    ATTR_PROFILE,
    ATTR_QUERY,
    ATTR_REASON,
    ATTR_TITLE,
    ATTR_WATCHED,
    DOMAIN,
    LIBRARY_TYPE_ALIASES,
    SERVICE_GET_ITEM,
    SERVICE_MARK_WATCHED,
    SERVICE_REFRESH_METADATA,
    SERVICE_SCAN_LIBRARY,
    SERVICE_SEARCH,
    SERVICE_SEND_MESSAGE,
    SERVICE_SET_FAVORITE,
    SERVICE_TERMINATE_SESSION,
)
from .coordinator import SilomaticConfigEntry, catalog_card
from .hub import Capability, usable_profiles
from .models import SiloLibrary

if TYPE_CHECKING:
    from .media_player import SiloPlayer

#: Length limit of the terminate operation in the API contract.
MAX_REASON_LENGTH = 1024

MODE_QUICK = "quick"
MODE_FULL = "full"
REFRESH_MODES = (MODE_QUICK, MODE_FULL)

#: Values of the catalog's type filter in the API contract.
CATALOG_MEDIA_TYPES = ("movie", "series", "episode", "audiobook", "ebook", "manga", "video")
DEFAULT_SEARCH_LIMIT = 10
MAX_SEARCH_LIMIT = 50

#: Cast members named in the summary of an item.
MAX_CAST = 10
#: Artwork of an item: the name in the response and the field of the API.
ARTWORK_FIELDS = (
    ("poster", "poster_url"),
    ("backdrop", "backdrop_url"),
    ("logo", "logo_url"),
    ("thumb", "thumb_url"),
    ("banner", "banner_url"),
)
RATING_FIELDS = ("source", "name", "score", "display")

#: The translated error for a capability that no configured key provides.
CAPABILITY_ERRORS = {
    Capability.SCAN: "scan_unavailable",
    Capability.LIBRARIES: "libraries_unavailable",
    Capability.CATALOG: "catalog_unavailable",
    Capability.REQUESTS: "requests_unavailable",
    Capability.REQUEST_DECISIONS: "request_decisions_unavailable",
}

_SEPARATORS = re.compile(r"[\s_-]+")


def _type_key(word: str) -> str:
    """Fold a library type so that "TV shows" and "tvshows" are one word."""
    return _SEPARATORS.sub("", word.casefold())


_LIBRARY_TYPES = {
    _type_key(word): name
    for name, aliases in LIBRARY_TYPE_ALIASES.items()
    for word in (name, *aliases)
}


def normalize_library_type(word: str | None) -> str | None:
    """Return Silo's own name for a library type, whichever word names it.

    The API does not fix the type names yet, so a word that is not a known
    alias stands for itself. That keeps a type this integration has not heard
    of selectable.
    """
    if not word:
        return None
    key = _type_key(word)
    return _LIBRARY_TYPES.get(key, key) or None


def _text(limit: int) -> Callable[[Any], str]:
    """Build a validator for text of at most ``limit`` characters."""

    def validate(value: Any) -> str:
        text = cv.string(value)
        if len(text) > limit:
            raise vol.Invalid(f"must be at most {limit} characters long")
        return text

    return validate


def _required_text(value: Any) -> str:
    """Validate an id or a search text: text that is not blank."""
    text = cv.string(value).strip()
    if not text:
        raise vol.Invalid("must not be empty")
    return text


# The text is checked where it is sent, which gives a translated error.
SEND_MESSAGE_SCHEMA = {
    vol.Required(ATTR_MESSAGE): cv.string,
    vol.Optional(ATTR_TITLE): cv.string,
}
TERMINATE_SESSION_SCHEMA = {vol.Optional(ATTR_REASON): _text(MAX_REASON_LENGTH)}

_SERVER_FIELDS = {vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string}
_LIBRARY_FIELDS = {
    **_SERVER_FIELDS,
    vol.Optional(ATTR_LIBRARY_ID): cv.string,
    vol.Optional(ATTR_LIBRARY_TYPE): cv.string,
}
_PROFILE_FIELDS = {**_SERVER_FIELDS, vol.Optional(ATTR_PROFILE): cv.string}

SCAN_LIBRARY_SCHEMA = vol.Schema(_LIBRARY_FIELDS)
REFRESH_METADATA_SCHEMA = vol.Schema(
    {
        **_LIBRARY_FIELDS,
        vol.Optional(ATTR_MODE, default=MODE_QUICK): vol.All(
            cv.string, vol.Lower, vol.In(REFRESH_MODES)
        ),
    }
)
MARK_WATCHED_SCHEMA = vol.Schema(
    {
        **_PROFILE_FIELDS,
        vol.Required(ATTR_CONTENT_ID): _required_text,
        vol.Optional(ATTR_WATCHED, default=True): cv.boolean,
    }
)
SET_FAVORITE_SCHEMA = vol.Schema(
    {
        **_PROFILE_FIELDS,
        vol.Required(ATTR_CONTENT_ID): _required_text,
        vol.Optional(ATTR_FAVORITE, default=True): cv.boolean,
    }
)
SEARCH_SCHEMA = vol.Schema(
    {
        **_PROFILE_FIELDS,
        vol.Required(ATTR_QUERY): _required_text,
        vol.Optional(ATTR_MEDIA_TYPE): vol.All(cv.string, vol.Lower, vol.In(CATALOG_MEDIA_TYPES)),
        vol.Optional(ATTR_LIBRARY_ID): cv.string,
        vol.Optional(ATTR_LIMIT, default=DEFAULT_SEARCH_LIMIT): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=MAX_SEARCH_LIMIT)
        ),
    }
)
GET_ITEM_SCHEMA = vol.Schema({**_PROFILE_FIELDS, vol.Required(ATTR_CONTENT_ID): _required_text})


def _optional(call: ServiceCall, key: str) -> str | None:
    """Read a text field of a call. A blank value counts as not given."""
    value = call.data.get(key)
    return (value.strip() or None) if isinstance(value, str) else None


@callback
def _async_get_entry(call: ServiceCall) -> SilomaticConfigEntry:
    """Find the loaded config entry a call addresses.

    The entry may be left out while exactly one server is loaded.
    """
    hass = call.hass
    if entry_id := _optional(call, ATTR_CONFIG_ENTRY_ID):
        return async_get_config_entry(hass, DOMAIN, entry_id)
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_loaded_entry")
    if len(entries) > 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="multiple_entries",
            translation_placeholders={
                "servers": ", ".join(sorted(entry.title for entry in entries))
            },
        )
    return entries[0]


def _capability_error(
    entry: SilomaticConfigEntry, capability: Capability
) -> ServiceValidationError:
    """Say what the configured keys of a server lack."""
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=CAPABILITY_ERRORS[capability],
        translation_placeholders={"server": entry.title},
    )


def _require(entry: SilomaticConfigEntry, capability: Capability) -> SiloClient:
    """Return the client of the key that provides a capability.

    A missing capability is a matter of the setup, not of the request, so it
    is reported before anything is sent.
    """
    hub = entry.runtime_data.hub
    if not hub.has(capability):
        raise _capability_error(entry, capability)
    return hub.client(capability)


def _request_error(err: SiloError, *, content_id: str | None = None) -> HomeAssistantError:
    """Turn a failed request into the error the user is shown."""
    placeholders: dict[str, str] | None = {"error": str(err)}
    if isinstance(err, SiloNotFoundError) and content_id is not None:
        key, placeholders = "item_not_found", {"content_id": content_id}
    elif isinstance(err, SiloAuthError):
        key, placeholders = "authentication_failed", None
    elif isinstance(err, SiloPermissionError):
        key = "permission_denied"
    elif isinstance(err, SiloRateLimitError):
        key, placeholders = "rate_limited", None
    elif isinstance(err, SiloUnavailableError):
        key = "server_error"
    elif isinstance(err, SiloConnectionError):
        key = "cannot_connect"
    else:
        key = "request_failed"
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


def _dicts(value: Any) -> list[dict[str, Any]]:
    """Keep the objects of a list the API returned."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _texts(document: dict[str, Any], fields: Sequence[tuple[str, str]]) -> dict[str, str]:
    """Copy text fields of an answer under the names a response uses."""
    return {
        name: document[field]
        for name, field in fields
        if isinstance(document.get(field), str) and document[field]
    }


def _library_summary(library: SiloLibrary) -> dict[str, Any]:
    """Describe a library in a response."""
    summary = {"library_id": library.library_id, "name": library.name}
    if library.library_type:
        summary["type"] = library.library_type
    return summary


def _find_library(known: Sequence[SiloLibrary], value: str) -> SiloLibrary | None:
    """Find a library by its id, or by its name when exactly one has that name."""
    for library in known:
        if library.library_id == value:
            return library
    folded = value.casefold()
    named = [library for library in known if library.name.strip().casefold() == folded]
    return named[0] if len(named) == 1 else None


def _select_libraries(entry: SilomaticConfigEntry, call: ServiceCall) -> list[SiloLibrary]:
    """Pick the libraries a call names: one by id, some by type, or all of them."""
    known = entry.runtime_data.libraries
    requested = _optional(call, ATTR_LIBRARY_ID)
    requested_type = _optional(call, ATTR_LIBRARY_TYPE)
    wanted = normalize_library_type(requested_type)

    if requested is not None:
        library = _find_library(known, requested)
        if library is None:
            # The list is read rarely and may lack a new library, so the
            # server decides whether the id exists.
            return [SiloLibrary(library_id=requested, name=requested, library_type=None)]
        actual = normalize_library_type(library.library_type)
        if wanted is not None and actual is not None and actual != wanted:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="library_type_mismatch",
                translation_placeholders={
                    "library": library.name,
                    "library_type": requested_type or wanted,
                    "actual_type": library.library_type or actual,
                },
            )
        return [library]

    if not known:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_libraries")
    if wanted is None:
        return list(known)
    matching = [item for item in known if normalize_library_type(item.library_type) == wanted]
    if not matching:
        types = sorted({item.library_type for item in known if item.library_type})
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="no_matching_library",
            translation_placeholders={
                "library_type": requested_type or wanted,
                "types": ", ".join(types) or "-",
            },
        )
    return matching


async def _async_start(
    libraries: Sequence[SiloLibrary],
    start: Callable[[SiloLibrary], Awaitable[dict[str, Any]]],
    failure_key: str,
) -> list[tuple[SiloLibrary, dict[str, Any]]]:
    """Start one job per library and return what the server answered.

    A library the server refuses does not keep the others from starting. An
    error that would repeat for every library ends the run at once.
    """
    started: list[tuple[SiloLibrary, dict[str, Any]]] = []
    failed: list[SiloLibrary] = []
    first: SiloError | None = None
    for library in libraries:
        try:
            started.append((library, await start(library)))
        except (
            SiloAuthError,
            SiloPermissionError,
            SiloRateLimitError,
            SiloConnectionError,
        ) as err:
            raise _request_error(err) from err
        except SiloError as err:
            failed.append(library)
            if first is None:
                first = err
    if first is None:
        return started
    if len(failed) == 1 and isinstance(first, SiloNotFoundError):
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="library_not_found",
            translation_placeholders={"library": failed[0].name},
        ) from first
    raise HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=failure_key,
        translation_placeholders={
            "libraries": ", ".join(library.name for library in failed),
            "error": str(first),
        },
    ) from first


async def async_scan_libraries(
    entry: SilomaticConfigEntry, libraries: Sequence[SiloLibrary]
) -> list[dict[str, Any]]:
    """Queue a scan of each library and describe what was started.

    The scan buttons use this as well as the action.
    """
    client = _require(entry, Capability.SCAN)
    started = await _async_start(
        libraries, lambda library: client.start_scan(library.library_id), "scan_failed"
    )
    return [
        {**_library_summary(library), **_texts(answer, (("mode", "mode"), ("status", "status")))}
        for library, answer in started
    ]


def _profile_id(entry: SilomaticConfigEntry, requested: str | None) -> str:
    """Return the id of the profile a catalog action acts as.

    A profile is named by its id or by its name.
    """
    hub = entry.runtime_data.hub
    default = hub.profile_id
    if default is None:
        raise _capability_error(entry, Capability.CATALOG)
    if requested is None or requested == default:
        return default
    names = {
        str(profile["id"]): str(profile.get("name") or "").strip()
        for profile in usable_profiles(hub.profiles)
    }
    if requested in names:
        return requested
    folded = requested.casefold()
    match: str | None = None
    for profile_id, name in names.items():
        if name == requested:
            return profile_id
        if match is None and name.casefold() == folded:
            match = profile_id
    if match is not None:
        return match
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="unknown_profile",
        translation_placeholders={
            "profile": requested,
            "profiles": ", ".join(sorted(name or profile_id for profile_id, name in names.items()))
            or "-",
        },
    )


async def _async_check_released(
    entry: SilomaticConfigEntry, call: ServiceCall, profile_id: str
) -> None:
    """Refuse a user a profile that the dashboards do not show them either.

    An administrator could release it, and what runs without a user was set up
    by one. Both may use every profile of the key's account.
    """
    user_id = call.context.user_id
    if user_id is None:
        return
    user = await call.hass.auth.async_get_user(user_id)
    if user is not None and user.is_admin:
        return
    runtime = entry.runtime_data
    if runtime.reader is not None and profile_id in await runtime.reader.released(entry.options):
        return
    names = {
        str(profile["id"]): str(profile.get("name") or "").strip()
        for profile in usable_profiles(runtime.hub.profiles)
    }
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="profile_not_released",
        translation_placeholders={"profile": names.get(profile_id) or profile_id},
    )


async def _async_catalog(entry: SilomaticConfigEntry, call: ServiceCall) -> tuple[SiloClient, str]:
    """Return the client and the profile id a catalog action works with."""
    client = _require(entry, Capability.CATALOG)
    profile_id = _profile_id(entry, _optional(call, ATTR_PROFILE))
    await _async_check_released(entry, call, profile_id)
    return client, profile_id


def _item_summary(client: SiloClient, item: dict[str, Any]) -> dict[str, Any]:
    """Keep what an automation or an assistant can use of an item's detail."""
    summary = catalog_card(item)
    overview = item.get("overview")
    if isinstance(overview, str) and overview:
        # The card shortens the text for state attributes. A response has
        # room for all of it.
        summary["overview"] = overview
    ratings = [
        {key: rating[key] for key in RATING_FIELDS if rating.get(key) is not None}
        for rating in _dicts(item.get("ratings"))
    ]
    if ratings:
        summary["ratings"] = ratings
    cast = [
        member["name"]
        for member in _dicts(item.get("cast"))
        if isinstance(member.get("name"), str) and member["name"]
    ]
    if cast:
        summary["cast"] = cast[:MAX_CAST]
    state = item.get("user_state")
    if isinstance(state, dict):
        for name, field in (("watched", "played"), ("favorite", "is_favorite")):
            if isinstance(state.get(field), bool):
                summary[name] = state[field]
    artwork: dict[str, str] = {}
    for name, field in ARTWORK_FIELDS:
        reference = item.get(field)
        url = client.absolute_url(reference) if isinstance(reference, str) else None
        if url:
            artwork[name] = url
    if artwork:
        summary["artwork"] = artwork
    return summary


async def _async_scan_library(call: ServiceCall) -> ServiceResponse:
    """Handle the action that scans libraries."""
    entry = _async_get_entry(call)
    _require(entry, Capability.SCAN)
    libraries = _select_libraries(entry, call)
    return {"scans": await async_scan_libraries(entry, libraries)}


async def _async_refresh_metadata(call: ServiceCall) -> ServiceResponse:
    """Handle the action that refreshes the metadata of libraries."""
    entry = _async_get_entry(call)
    client = _require(entry, Capability.LIBRARIES)
    libraries = _select_libraries(entry, call)
    mode: str = call.data[ATTR_MODE]
    started = await _async_start(
        libraries,
        lambda library: client.refresh_metadata(library.library_id, mode=mode),
        "refresh_failed",
    )
    return {
        "jobs": [
            {
                **_library_summary(library),
                **_texts(job, (("job_id", "id"), ("kind", "kind"), ("state", "state"))),
            }
            for library, job in started
        ]
    }


async def _async_mark_watched(call: ServiceCall) -> None:
    """Handle the action that marks an item watched or unwatched."""
    entry = _async_get_entry(call)
    _, profile_id = await _async_catalog(entry, call)
    content_id: str = call.data[ATTR_CONTENT_ID]
    try:
        await entry.runtime_data.hub.set_watched(profile_id, content_id, call.data[ATTR_WATCHED])
    except SiloError as err:
        raise _request_error(err, content_id=content_id) from err


async def _async_set_favorite(call: ServiceCall) -> None:
    """Handle the action that adds an item to the favorites or removes it."""
    entry = _async_get_entry(call)
    _, profile_id = await _async_catalog(entry, call)
    content_id: str = call.data[ATTR_CONTENT_ID]
    try:
        await entry.runtime_data.hub.set_favorite(profile_id, content_id, call.data[ATTR_FAVORITE])
    except SiloError as err:
        raise _request_error(err, content_id=content_id) from err


async def _async_search(call: ServiceCall) -> ServiceResponse:
    """Handle the action that searches the catalog."""
    entry = _async_get_entry(call)
    client, profile_id = await _async_catalog(entry, call)
    library_id = _optional(call, ATTR_LIBRARY_ID)
    if library_id is not None:
        library = _find_library(entry.runtime_data.libraries, library_id)
        if library is not None:
            library_id = library.library_id
    try:
        page = await client.catalog(
            profile_id,
            q=call.data[ATTR_QUERY],
            type=call.data.get(ATTR_MEDIA_TYPE),
            library_id=library_id,
            limit=call.data[ATTR_LIMIT],
        )
    except SiloError as err:
        raise _request_error(err) from err
    items = [catalog_card(item) for item in _dicts(page.get("items"))]
    total = page.get("total")
    if isinstance(total, bool) or not isinstance(total, int):
        return {"items": items, "total": len(items), "total_exact": False}
    # The server may estimate the number, and says so.
    return {"items": items, "total": total, "total_exact": page.get("total_exact") is True}


async def _async_get_item(call: ServiceCall) -> ServiceResponse:
    """Handle the action that reads one item of the catalog."""
    entry = _async_get_entry(call)
    client, profile_id = await _async_catalog(entry, call)
    content_id: str = call.data[ATTR_CONTENT_ID]
    try:
        item = await client.catalog_item(profile_id, content_id)
    except SiloError as err:
        raise _request_error(err, content_id=content_id) from err
    summary = _item_summary(client, item)
    summary.setdefault("content_id", content_id)
    return summary


async def _async_send_message(player: SiloPlayer, call: ServiceCall) -> ServiceResponse:
    """Handle the action that shows a message, for one of the targeted players.

    A function instead of the name of the method, because only the call tells
    whether a response was asked for.
    """
    return await player.async_send_message(
        call.data[ATTR_MESSAGE],
        call.data.get(ATTR_TITLE),
        return_response=call.return_response,
    )


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the integration. Called once, from ``async_setup``."""
    async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_SEND_MESSAGE,
        entity_domain=Platform.MEDIA_PLAYER,
        schema=SEND_MESSAGE_SCHEMA,
        func=_async_send_message,
        supports_response=SupportsResponse.OPTIONAL,
    )
    async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_TERMINATE_SESSION,
        entity_domain=Platform.MEDIA_PLAYER,
        schema=TERMINATE_SESSION_SCHEMA,
        func="async_terminate_session",
    )
    # Work for the whole server is for administrators of Home Assistant.
    # Automations run without a user and may start it as well.
    for name, handler, schema in (
        (SERVICE_SCAN_LIBRARY, _async_scan_library, SCAN_LIBRARY_SCHEMA),
        (SERVICE_REFRESH_METADATA, _async_refresh_metadata, REFRESH_METADATA_SCHEMA),
    ):
        async_register_admin_service(
            hass, DOMAIN, name, handler, schema, supports_response=SupportsResponse.OPTIONAL
        )
    for name, handler, schema, response in (
        (SERVICE_MARK_WATCHED, _async_mark_watched, MARK_WATCHED_SCHEMA, SupportsResponse.NONE),
        (SERVICE_SET_FAVORITE, _async_set_favorite, SET_FAVORITE_SCHEMA, SupportsResponse.NONE),
        (SERVICE_SEARCH, _async_search, SEARCH_SCHEMA, SupportsResponse.ONLY),
        (SERVICE_GET_ITEM, _async_get_item, GET_ITEM_SCHEMA, SupportsResponse.ONLY),
    ):
        hass.services.async_register(
            DOMAIN, name, handler, schema=schema, supports_response=response
        )
