"""The data behind the library card: websocket commands and a view for pictures.

Silo answers per profile, with that profile's limits, progress and favorites,
and Home Assistant's users are not Silo's profiles. Any user who is signed in
can send a command by hand. So every command names the media player of a
profile and passes ``_admit``: the user may read (or, to change something,
control) that player, the profile belongs to the account whose key browses, and
the options release it to dashboards. The view checks the same again.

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
from .const import DOMAIN
from .coordinator import SilomaticConfigEntry, SilomaticRuntime
from .hub import Capability, SiloCapabilityError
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

IMAGE_URL: Final = "/api/silomatic/image/{entry_id}/{profile_id}/{content_id}/{kind}/{size}"
#: How long a picture's address is good for.
SIGNATURE_LIFE: Final = timedelta(hours=24)
#: How long it is handed out again. What remains after that is at least as long
#: as a browser may keep the picture, and longer than an open card waits before
#: it asks for new addresses (``LONGEST_REST`` in ``frontend/library-api.js``).
ADDRESS_REUSE: Final = timedelta(hours=8)
BROWSER_LIFE: Final = timedelta(hours=16)

_DATA_ADDRESSES: Final = "library_addresses"
_PREFIX: Final = f"{DOMAIN}/library/"

_ID = vol.All(str, vol.Match(ID_PATTERN.pattern + r"\Z"))
_ENTITY = {vol.Required("entity_id"): cv.entity_id}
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

    entry: SilomaticConfigEntry
    profile_id: str
    #: Account and profile, as sessions name them.
    profile_key: tuple[str, str]

    @property
    def runtime(self) -> SilomaticRuntime:
        return self.entry.runtime_data


# ---------------------------------------------------------------------- access


def _not_found() -> _Refusal:
    return _Refusal(
        websocket_api.ERR_NOT_FOUND, "No loaded Silomatic profile player has this entity id"
    )


def _may(user: User, entity_id: str, policy: str) -> bool:
    return user.permissions.check_entity(entity_id, policy)


async def _admit(
    hass: HomeAssistant, user: User, entity_id: str, policy: str = POLICY_READ
) -> _Access:
    """Check a request. Raises ``_Refusal``.

    The user's rights come first, so that somebody without them learns nothing
    about which players exist.
    """
    if not _may(user, entity_id, policy):
        raise _Refusal(websocket_api.ERR_UNAUTHORIZED, "You may not use this player")
    entity = er.async_get(hass).async_get(entity_id)
    if (
        entity is None
        or entity.platform != DOMAIN
        or entity.domain != MEDIA_PLAYER_DOMAIN
        or entity.disabled_by is not None
        or entity.config_entry_id is None
    ):
        raise _not_found()
    entry = _loaded_entry(hass, entity.config_entry_id)
    if entry is None:
        raise _not_found()
    runtime: SilomaticRuntime = entry.runtime_data
    profile_id = _own_profile(entry, entity.unique_id)
    if profile_id is None:
        others = (
            profile_unique_id(entry, key, MEDIA_PLAYER_DOMAIN) for key in runtime.server.profiles
        )
        if entity.unique_id in others:
            raise _Refusal(
                websocket_api.ERR_NOT_SUPPORTED,
                "The API key cannot read the library of this profile",
            )
        raise _not_found()
    if not await _is_released(entry, profile_id):
        raise _Refusal(
            websocket_api.ERR_UNAUTHORIZED, "This profile is not released for dashboards"
        )
    return _Access(entry, profile_id, (_account(runtime), profile_id))


def _loaded_entry(hass: HomeAssistant, entry_id: str) -> SilomaticConfigEntry | None:
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        return None
    return entry


def _account(runtime: SilomaticRuntime) -> str:
    """Id of the account whose key browses the catalog."""
    hub = runtime.hub
    if not hub.has(Capability.CATALOG):
        return ""
    return str(hub.access(Capability.CATALOG).account.get("id") or "")


def _own_profile(entry: SilomaticConfigEntry, unique_id: str) -> str | None:
    """Profile behind a player, when the browsing key's account has it."""
    runtime: SilomaticRuntime = entry.runtime_data
    account = _account(runtime)
    if not account or runtime.reader is None:
        return None
    for row in runtime.hub.profiles:
        profile_id = str(row.get("id") or "")
        if profile_id and unique_id == profile_unique_id(
            entry, (account, profile_id), MEDIA_PLAYER_DOMAIN
        ):
            return profile_id
    return None


async def _is_released(entry: SilomaticConfigEntry, profile_id: str) -> bool:
    runtime: SilomaticRuntime = entry.runtime_data
    if runtime.reader is None:
        return False
    return profile_id in await runtime.reader.released(entry.options)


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


class SilomaticImageView(HomeAssistantView):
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
    name = "api:silomatic:image"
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
        if entry is None or not await self._may_see(user, entry, profile_id):
            return missing
        # The wait above may have outlived the entry.
        pictures = entry.runtime_data.pictures
        if pictures is None:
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

    async def _may_see(self, user: User, entry: SilomaticConfigEntry, profile_id: str) -> bool:
        """Repeat the checks of the commands for a picture.

        A signed address carries a user of Home Assistant's own who may read
        everything; it was given to somebody who had passed them. With a login
        instead of a signature, the user is the one who asks.
        """
        account = _account(entry.runtime_data)
        unique_id = profile_unique_id(entry, (account, profile_id), MEDIA_PLAYER_DOMAIN)
        if _own_profile(entry, unique_id) != profile_id:
            return False
        registry = er.async_get(self._hass)
        entity_id = registry.async_get_entity_id(MEDIA_PLAYER_DOMAIN, DOMAIN, unique_id)
        entity = registry.async_get(entity_id) if entity_id else None
        if entity is None or entity.disabled_by is not None:
            return False
        if not _may(user, entity.entity_id, POLICY_READ):
            return False
        return await _is_released(entry, profile_id)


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
        return websocket_api.ERR_NOT_FOUND, "Silo does not have this for the profile"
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


@websocket_api.websocket_command({vol.Required("type"): f"{_PREFIX}overview", **_ENTITY})
@websocket_api.async_response
@_answered
async def _overview(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> dict[str, Any]:
    """Whose library it is, what it is made of and whether it can be changed."""
    access = await _admit(hass, connection.user, msg["entity_id"])
    hub = access.runtime.hub
    libraries = await _reader(access).libraries(access.profile_id)
    name = next(
        (row.get("name") for row in hub.profiles if str(row.get("id")) == access.profile_id), None
    )
    return {
        "profile": {"name": name} if isinstance(name, str) and name else {},
        "libraries": libraries,
        "can_write": hub.can_write_state_for(access.profile_id)
        and _may(connection.user, msg["entity_id"], POLICY_CONTROL),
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
                **_ENTITY,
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
    access = await _admit(hass, connection.user, msg["entity_id"])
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
        **_ENTITY,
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
    access = await _admit(hass, connection.user, msg["entity_id"])
    shelf = _shelf(hass, access, msg, backdrop_size=BACKDROP_SIZE)
    return await _reader(access).item(access.profile_id, msg["content_id"], shelf)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{_PREFIX}episodes",
        **_ENTITY,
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
    access = await _admit(hass, connection.user, msg["entity_id"])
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
                **_ENTITY,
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
    access = await _admit(hass, connection.user, msg["entity_id"], POLICY_CONTROL)
    hub = access.runtime.hub
    if not hub.can_write_state_for(access.profile_id):
        raise _Refusal(websocket_api.ERR_NOT_SUPPORTED, "The API key may not change this")
    # The hub tells the subscribers, as it does for the actions.
    if "watched" in msg:
        await hub.set_watched(access.profile_id, msg["content_id"], msg["watched"])
    if "favorite" in msg:
        await hub.set_favorite(access.profile_id, msg["content_id"], msg["favorite"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): f"{_PREFIX}subscribe", **_ENTITY})
@websocket_api.async_response
@_answered
async def _subscribe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Tell the card when to read again."""
    message_id, entity_id = msg["id"], msg["entity_id"]

    @callback
    def nothing_yet() -> None:
        """Hold the place of the subscription while the request is checked."""

    connection.subscriptions[message_id] = nothing_yet
    try:
        access = await _admit(hass, connection.user, entity_id)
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
        if _may(connection.user, entity_id, POLICY_READ):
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
    for command in (_overview, _items, _item, _episodes, _set_state, _subscribe):
        websocket_api.async_register_command(hass, command)
    hass.http.register_view(SilomaticImageView(hass))
