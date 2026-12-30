"""The data behind the library card: websocket commands and a view for pictures.

Silo answers per profile, with that profile's limits, progress and favorites,
and Home Assistant's users are not Silo's profiles. Any user who is signed in
can send a command by hand. So every command names an entity and passes
``_admit``: the user may read (or, to change something, control) that entity,
the profile belongs to the account whose key browses, and the options release
it to dashboards. The view checks the same again.

The entity is the media player of a profile. Only a key that sees what is
played gives profiles a player, so there is a second way in: the event entity
of the library, which every key that browses has. With it a command may name
one of the account's profiles; without a name it is the one in the options. A
profile that has a player still asks for the rights to that, too.

Nothing sent from here holds an address of the server, a link it signed or a
text of its errors, except the page a person opens in Silo (``open_url``).

This module imports the web server. ``__init__`` loads it only when there is one.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from functools import wraps
from http import HTTPStatus
import logging
import time
from typing import Any, Final

from aiohttp import web
from homeassistant.auth.models import User
from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.components.http import KEY_AUTHENTICATED, KEY_HASS_USER, HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, entity_registry as er
import voluptuous as vol

from .api import SiloApiError, SiloError, SiloNotFoundError, SiloPermissionError
from .artwork import AddressBook, PictureRef
from .browse import (
    DEFAULT_LIMIT,
    FILTERS,
    MAX_CURSOR,
    MAX_LIMIT,
    MEDIA_TYPES,
    SEARCH,
    SORTS,
    SOURCES,
    CursorError,
    ItemsRequest,
)
from .const import DOMAIN, KEY_LIBRARY
from .coordinator import HaSiloConfigEntry, HaSiloRuntime
from .entity import server_unique_id
from .hub import Capability, SiloCapabilityError, find_profile, profile_names
from .library_watch import async_watch_library
from .players import profile_unique_id
from .shelf import (
    BACKDROP_SIZE,
    ID_PATTERN,
    STILL_SIZE,
    Art,
    PictureAddress,
    Shelf,
    is_id,
    poster_size,
    web_address,
)

_LOGGER = logging.getLogger(__name__)

IMAGE_URL: Final = "/api/ha_silo/image/{entry_id}/{profile_id}/{content_id}/{kind}/{size}"
#: How long a picture's address is good for.
SIGNATURE_LIFE: Final = timedelta(hours=24)
#: How long it is handed out again. What remains after that is at least as long
#: as a browser may keep the picture, and longer than an open card waits before
#: it asks for new addresses (``LONGEST_REST`` in ``frontend/library-api.js``).
ADDRESS_REUSE: Final = timedelta(hours=8)
BROWSER_LIFE: Final = timedelta(hours=16)

_DATA_ADDRESSES: Final = "library_addresses"
_PREFIX: Final = f"{DOMAIN}/library/"

#: Code for the card when it is Silo that has no such library or title. The
#: options that a card is told to check are others than those behind "not found".
ERR_NOT_IN_SILO: Final = "not_in_silo"

_ID = vol.All(str, vol.Match(ID_PATTERN.pattern + r"\Z"))
_ENTITY = {vol.Required("entity_id"): cv.entity_id}
#: Whose library it is about. A player says that by itself, so the profile, an id
#: or a name, only counts next to the library entity.
_WHOSE = {**_ENTITY, vol.Optional("profile"): vol.All(str, vol.Length(min=1, max=200))}
_IMAGE_WIDTH = {vol.Optional("image_width"): vol.All(vol.Coerce(int), vol.Range(min=1, max=10_000))}


class _Refusal(Exception):
    """Why a command is not carried out, as the card is told."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class _Access:
    """An admitted request: whose library it is about."""

    entry: HaSiloConfigEntry
    profile_id: str
    #: What the user needs the rights to: the entity the request names and, when
    #: that is another one, the player of the profile.
    entity_ids: tuple[str, ...]

    @property
    def runtime(self) -> HaSiloRuntime:
        return self.entry.runtime_data

    @property
    def profile_key(self) -> tuple[str, str]:
        """Account and profile, as sessions name them."""
        return _account(self.runtime), self.profile_id

    def allows(self, user: User, policy: str) -> bool:
        return all(_may(user, entity_id, policy) for entity_id in self.entity_ids)


# ---------------------------------------------------------------------- access


def _not_found() -> _Refusal:
    return _Refusal(
        websocket_api.ERR_NOT_FOUND,
        "No loaded ha-silo server has a profile or a library with this entity id",
    )


def _may(user: User, entity_id: str, policy: str) -> bool:
    return user.permissions.check_entity(entity_id, policy)


async def _admit(
    hass: HomeAssistant, user: User, msg: dict[str, Any], policy: str = POLICY_READ
) -> _Access:
    """Check a request. Raises ``_Refusal``."""
    entry, entity = _named_entity(hass, user, msg["entity_id"], policy)
    if entity.domain == MEDIA_PLAYER_DOMAIN:
        profile_id = _profile_of_player(entry, entity.unique_id)
        entity_ids = (entity.entity_id,)
    elif _is_library(entry, entity):
        profile_id = _chosen_profile(entry, msg.get("profile"))
        player = _player_of(hass, entry, profile_id)
        entity_ids = (entity.entity_id, player) if player else (entity.entity_id,)
    else:
        raise _not_found()
    access = _Access(entry, profile_id, entity_ids)
    if not access.allows(user, policy):
        raise _Refusal(websocket_api.ERR_UNAUTHORIZED, "You may not use the player of this profile")
    if profile_id not in await _released(entry):
        raise _Refusal(
            websocket_api.ERR_UNAUTHORIZED, "This profile is not released for dashboards"
        )
    if _loaded_entry(hass, entry.entry_id) is None:
        # Unloaded while Silo was asked, and what it kept went with it.
        raise _not_found()
    return access


def _named_entity(
    hass: HomeAssistant, user: User, entity_id: str, policy: str
) -> tuple[HaSiloConfigEntry, er.RegistryEntry]:
    """Entity a request names, and the server it belongs to.

    The user's rights come first, so that somebody without them learns nothing
    about which entities exist.
    """
    if not _may(user, entity_id, policy):
        raise _Refusal(websocket_api.ERR_UNAUTHORIZED, "You may not use this entity")
    entity = er.async_get(hass).async_get(entity_id)
    if (
        entity is None
        or entity.platform != DOMAIN
        or entity.disabled_by is not None
        or entity.config_entry_id is None
    ):
        raise _not_found()
    entry = _loaded_entry(hass, entity.config_entry_id)
    if entry is None:
        raise _not_found()
    return entry, entity


def _loaded_entry(hass: HomeAssistant, entry_id: str) -> HaSiloConfigEntry | None:
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        return None
    return entry


def _account(runtime: HaSiloRuntime) -> str:
    """Id of the account whose key browses the catalog, empty when it is not known."""
    hub = runtime.hub
    if not hub.has(Capability.CATALOG):
        return ""
    return hub.access(Capability.CATALOG).account_id


def _profile_of_player(entry: HaSiloConfigEntry, unique_id: str) -> str:
    """Profile behind a player, when the browsing key's account has it."""
    runtime: HaSiloRuntime = entry.runtime_data
    account = _account(runtime)
    if account and runtime.reader is not None:
        for profile_id in profile_names(runtime.hub.profiles):
            key = (account, profile_id)
            if unique_id == profile_unique_id(entry, key, MEDIA_PLAYER_DOMAIN):
                return profile_id
    others = (profile_unique_id(entry, key, MEDIA_PLAYER_DOMAIN) for key in runtime.server.profiles)
    if unique_id in others:
        raise _Refusal(
            websocket_api.ERR_NOT_SUPPORTED, "The API key cannot read the library of this profile"
        )
    raise _not_found()


def _is_library(entry: HaSiloConfigEntry, entity: er.RegistryEntry) -> bool:
    """Whether an entity of the server is the one that stands for the library."""
    return entity.domain == Platform.EVENT and entity.unique_id == server_unique_id(
        entry, KEY_LIBRARY
    )


def _chosen_profile(entry: HaSiloConfigEntry, wanted: str | None) -> str:
    """Profile that a request for the library entity names, or the one in the options."""
    runtime: HaSiloRuntime = entry.runtime_data
    default = runtime.hub.profile_id
    if default is None or runtime.reader is None:
        raise _Refusal(websocket_api.ERR_NOT_SUPPORTED, "The API key cannot read the library")
    if wanted is None:
        return default
    profile_id = find_profile(runtime.hub.profiles, wanted)
    if profile_id is None:
        raise _Refusal(
            websocket_api.ERR_NOT_FOUND, "The account of the API key has no such profile"
        )
    return profile_id


@callback
def _player_of(hass: HomeAssistant, entry: HaSiloConfigEntry, profile_id: str) -> str | None:
    """Entity id of a profile's player, unless it has none or it is disabled."""
    key = (_account(entry.runtime_data), profile_id)
    return _enabled(hass, MEDIA_PLAYER_DOMAIN, profile_unique_id(entry, key, MEDIA_PLAYER_DOMAIN))


@callback
def _enabled(hass: HomeAssistant, domain: str, unique_id: str) -> str | None:
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
    entity = registry.async_get(entity_id) if entity_id else None
    return entity.entity_id if entity is not None and entity.disabled_by is None else None


async def _released(entry: HaSiloConfigEntry) -> set[str]:
    """Ids of the profiles that the options release to dashboards."""
    runtime: HaSiloRuntime = entry.runtime_data
    return set() if runtime.reader is None else await runtime.reader.released(entry.options)


# -------------------------------------------------------------------- pictures


def _picture_address(hass: HomeAssistant, access: _Access) -> PictureAddress:
    """How pictures of one answer get their address on Home Assistant."""
    book: AddressBook = hass.data[DOMAIN][_DATA_ADDRESSES]
    pictures = access.runtime.pictures

    def address(content_id: str, art: Art, size: int) -> str | None:
        ref = PictureRef(access.profile_id, content_id, art.kind, size, art.token)
        if pictures is None or not ref.is_valid or not is_id(access.entry.entry_id):
            return None
        pictures.remember(ref, art)
        path = IMAGE_URL.format(
            entry_id=access.entry.entry_id,
            profile_id=ref.profile_id,
            content_id=ref.content_id,
            kind=ref.kind,
            size=ref.size,
        )
        return book.address(f"{path}?v={ref.token}")

    return address


def _shelf(hass: HomeAssistant, access: _Access, msg: dict[str, Any], **sizes: int) -> Shelf:
    return Shelf(
        _picture_address(hass, access),
        web_address(access.entry.options, access.runtime.hub.url),
        poster_size(msg.get("image_width")),
        **sizes,
    )


class HaSiloImageView(HomeAssistantView):
    """Serve the picture of a title.

    The path is made of ids, never of an address, so the view cannot be made to
    fetch anything but artwork of the server behind the entry.

    Home Assistant checks the signature or the login of every request, but it
    is this view that refuses the ones without. With ``requires_auth`` Home
    Assistant would answer them with 401 and count each as a failed login: a
    notification, and a step towards banning the browser. An open page holds
    such addresses after every restart, because the signatures end with it.
    """

    url = IMAGE_URL
    name = "api:ha_silo:image"
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        """Bind the view to Home Assistant."""
        self._hass = hass

    async def get(
        self,
        request: web.Request,
        entry_id: str,
        profile_id: str,
        content_id: str,
        kind: str,
        size: str,
    ) -> web.Response:
        """Answer with the picture, or with nothing but a status."""
        # Whatever is wrong, the answer is "not found", never a 401.
        missing = web.Response(status=HTTPStatus.NOT_FOUND)
        user = request.get(KEY_HASS_USER)
        if not request.get(KEY_AUTHENTICATED) or user is None:
            return missing
        if not (size.isascii() and size.isdigit() and len(size) <= 5):
            return missing
        ref = PictureRef(profile_id, content_id, kind, int(size), request.query.get("v", ""))
        if not ref.is_valid:
            return missing
        entry = _loaded_entry(self._hass, entry_id)
        if entry is None:
            return missing
        pictures = entry.runtime_data.pictures
        if pictures is None or not await self._may_see(user, entry, profile_id):
            return missing
        try:
            picture = await pictures.fetch(ref)
        except SiloNotFoundError:
            return missing
        except SiloError as err:
            _LOGGER.debug("Reading a picture failed: %s", err)
            return web.Response(status=HTTPStatus.BAD_GATEWAY)
        return web.Response(
            body=picture.data,
            content_type=picture.content_type,
            headers={
                "Cache-Control": f"private, max-age={int(BROWSER_LIFE.total_seconds())}",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def _may_see(self, user: User, entry: HaSiloConfigEntry, profile_id: str) -> bool:
        """Repeat the checks of the commands for a picture.

        A signed address carries a user of Home Assistant's own who may read
        everything; it was given to somebody who had passed them. With a login
        instead of a signature, the user is the one who asks.
        """
        if profile_id not in profile_names(entry.runtime_data.hub.profiles):
            return False
        entity_id = _player_of(self._hass, entry, profile_id) or _enabled(
            self._hass, Platform.EVENT, server_unique_id(entry, KEY_LIBRARY)
        )
        if entity_id is None or not _may(user, entity_id, POLICY_READ):
            return False
        return profile_id in await _released(entry)


# -------------------------------------------------------------------- commands

type _Command = Callable[
    [HomeAssistant, websocket_api.ActiveConnection, dict[str, Any]], Awaitable[dict[str, Any]]
]


def _failure(err: Exception) -> tuple[str, str]:
    """Code and text for the card. The server's own words stay out of both."""
    if isinstance(err, _Refusal):
        return err.code, err.message
    if isinstance(err, CursorError):
        return websocket_api.ERR_INVALID_FORMAT, "The cursor does not belong to this request"
    if isinstance(err, SiloNotFoundError):
        return ERR_NOT_IN_SILO, "Silo does not have this for the profile"
    if isinstance(err, (SiloPermissionError, SiloCapabilityError)):
        return websocket_api.ERR_NOT_SUPPORTED, "The API key may not do this"
    if isinstance(err, SiloApiError) and err.status in (400, 422):
        return websocket_api.ERR_INVALID_FORMAT, "Silo did not accept the request"
    return websocket_api.ERR_UNKNOWN_ERROR, "Silo did not answer as expected"


def _answered(command: _Command) -> Any:
    """Send what a command returns, or why it could not."""

    @wraps(command)
    async def handle(
        hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
    ) -> None:
        try:
            result = await command(hass, connection, msg)
        except (_Refusal, CursorError, SiloError) as err:
            code, message = _failure(err)
            if not isinstance(err, _Refusal):
                _LOGGER.debug("%s failed: %s", msg["type"], err)
            connection.send_error(msg["id"], code, message)
            return
        connection.send_result(msg["id"], result)

    return handle


@websocket_api.websocket_command({vol.Required("type"): f"{_PREFIX}profiles", **_ENTITY})
@websocket_api.async_response
@_answered
async def _profiles(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> dict[str, Any]:
    """Profiles that a card on the library entity can choose from.

    The one in the options may be missing: it can be a profile that is not
    released, and a card may still show another.
    """
    user = connection.user
    entry, entity = _named_entity(hass, user, msg["entity_id"], POLICY_READ)
    if not _is_library(entry, entity):
        raise _not_found()
    default = _chosen_profile(entry, None)
    profiles = []
    for profile_id, name in profile_names(entry.runtime_data.hub.profiles).items():
        player = _player_of(hass, entry, profile_id)
        if player is None or _may(user, player, POLICY_READ):
            row = {"id": profile_id, "name": name or profile_id, "default": profile_id == default}
            profiles.append(row)
    released = await _released(entry)
    return {"profiles": [row for row in profiles if row["id"] in released]}


@websocket_api.websocket_command({vol.Required("type"): f"{_PREFIX}overview", **_WHOSE})
@websocket_api.async_response
@_answered
async def _overview(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> dict[str, Any]:
    """Whose library it is, what it is made of and whether it can be changed."""
    access = await _admit(hass, connection.user, msg)
    hub = access.runtime.hub
    libraries = await _reader(access).libraries(access.profile_id)
    name = profile_names(hub.profiles).get(access.profile_id)
    return {
        "profile": {"name": name} if name else {},
        "libraries": libraries,
        "can_write": hub.can_write_state_for(access.profile_id)
        and access.allows(connection.user, POLICY_CONTROL),
    }


def _reader(access: _Access) -> Any:
    # Without a reader nobody is admitted.
    reader = access.runtime.reader
    assert reader is not None
    return reader


def _needs_a_query(msg: dict[str, Any]) -> dict[str, Any]:
    if msg["source"] == SEARCH and not msg.get("query", "").strip():
        raise vol.Invalid("a search needs a query", path=["query"])
    return msg


@websocket_api.websocket_command(
    vol.All(
        vol.Schema(
            {
                vol.Required("type"): f"{_PREFIX}items",
                **_WHOSE,
                **_IMAGE_WIDTH,
                vol.Required("source"): vol.In(SOURCES),
                vol.Optional("library_id"): _ID,
                vol.Optional("media_type"): vol.In(MEDIA_TYPES),
                vol.Optional("filter", default="all"): vol.In(FILTERS),
                vol.Optional("sort", default="added"): vol.In(tuple(SORTS)),
                vol.Optional("descending"): bool,
                vol.Optional("query"): vol.All(str, vol.Length(min=1, max=200)),
                vol.Optional("limit", default=DEFAULT_LIMIT): vol.All(
                    int, vol.Range(min=1, max=MAX_LIMIT)
                ),
                vol.Optional("cursor"): vol.All(str, vol.Length(min=1, max=MAX_CURSOR)),
            }
        ),
        _needs_a_query,
    )
)
@websocket_api.async_response
@_answered
async def _items(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> dict[str, Any]:
    """One page of a list of titles."""
    access = await _admit(hass, connection.user, msg)
    shelf = _shelf(hass, access, msg)
    request = ItemsRequest(
        source=msg["source"],
        library_id=msg.get("library_id"),
        media_type=msg.get("media_type"),
        watched=msg["filter"],
        sort=msg["sort"],
        descending=msg.get("descending"),
        query=msg.get("query"),
        limit=msg["limit"],
        cursor=msg.get("cursor"),
    )
    return await _reader(access).items(access.profile_id, request, shelf)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{_PREFIX}item",
        **_WHOSE,
        **_IMAGE_WIDTH,
        vol.Required("content_id"): _ID,
    }
)
@websocket_api.async_response
@_answered
async def _item(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> dict[str, Any]:
    """One title in detail."""
    access = await _admit(hass, connection.user, msg)
    shelf = _shelf(hass, access, msg, backdrop_size=BACKDROP_SIZE)
    return await _reader(access).item(access.profile_id, msg["content_id"], shelf)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{_PREFIX}episodes",
        **_WHOSE,
        vol.Required("series_id"): _ID,
        vol.Required("season_number"): vol.All(int, vol.Range(min=0, max=100_000)),
    }
)
@websocket_api.async_response
@_answered
async def _episodes(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> dict[str, Any]:
    """Episodes of one season."""
    access = await _admit(hass, connection.user, msg)
    shelf = _shelf(hass, access, msg, backdrop_size=STILL_SIZE)
    items = await _reader(access).episodes(
        access.profile_id, msg["series_id"], msg["season_number"], shelf
    )
    return {"items": items}


@websocket_api.websocket_command(
    vol.All(
        vol.Schema(
            {
                vol.Required("type"): f"{_PREFIX}set_state",
                **_WHOSE,
                vol.Required("content_id"): _ID,
                vol.Optional("watched"): bool,
                vol.Optional("favorite"): bool,
            }
        ),
        cv.has_at_least_one_key("watched", "favorite"),
    )
)
@websocket_api.async_response
@_answered
async def _set_state(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> dict[str, Any]:
    """Mark a title watched or favorite, or take that back."""
    access = await _admit(hass, connection.user, msg, POLICY_CONTROL)
    hub = access.runtime.hub
    if not hub.can_write_state_for(access.profile_id):
        raise _Refusal(websocket_api.ERR_NOT_SUPPORTED, "The API key may not change this")
    # The hub tells the subscribers, as it does for the actions.
    if "watched" in msg:
        await hub.set_watched(access.profile_id, msg["content_id"], msg["watched"])
    if "favorite" in msg:
        await hub.set_favorite(access.profile_id, msg["content_id"], msg["favorite"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): f"{_PREFIX}subscribe", **_WHOSE})
@websocket_api.async_response
@_answered
async def _subscribe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Tell the card when to read again."""
    message_id = msg["id"]

    @callback
    def nothing_yet() -> None:
        """Hold the place of the subscription while the request is checked."""

    connection.subscriptions[message_id] = nothing_yet
    try:
        access = await _admit(hass, connection.user, msg)
    except BaseException:
        connection.subscriptions.pop(message_id, None)
        raise
    if connection.subscriptions.get(message_id) is not nothing_yet:
        # The connection closed meanwhile, and nobody would end a subscription.
        return

    @callback
    def send(reason: str) -> None:
        # Rights may be taken away while the card is open. What a message says
        # is little, but it is about somebody's profile.
        if access.allows(connection.user, POLICY_READ):
            connection.send_message(websocket_api.event_message(message_id, {"reason": reason}))

    connection.subscriptions[message_id] = async_watch_library(
        hass, access.runtime, access.profile_key, send
    )


# ---------------------------------------------------------------- registration


@callback
def async_register_library_api(hass: HomeAssistant) -> None:
    """Register the commands and the view, once for all servers."""
    data = hass.data.setdefault(DOMAIN, {})
    if _DATA_ADDRESSES in data:
        return

    def sign(path: str) -> str:
        # Home Assistant's own read-only user signs. The addresses are shared by
        # everybody who may see the profile, and outlive a single login.
        return async_sign_path(hass, path, SIGNATURE_LIFE, use_content_user=True)

    data[_DATA_ADDRESSES] = AddressBook(sign, time.monotonic, reuse=ADDRESS_REUSE.total_seconds())
    for command in (_profiles, _overview, _items, _item, _episodes, _set_state, _subscribe):
        websocket_api.async_register_command(hass, command)
    hass.http.register_view(HaSiloImageView(hass))
