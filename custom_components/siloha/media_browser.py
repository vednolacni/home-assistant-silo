"""Silo's library in Home Assistant's media browser, on players that can start a title.

The browser asks for one level at a time and names it by the type and id it was
given for it before. Both come back through a browser, so nothing in them is
trusted. Titles are read and shaped by the code behind the library card, as one
profile sees them. No link of Silo's gets out: pictures are named by ids and
fetched by the player.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import re
from typing import Any, Final

from homeassistant.components.media_player import BrowseError, BrowseMedia, MediaClass, MediaType
from homeassistant.core import HomeAssistant
from homeassistant.helpers.translation import async_get_translations

from .api import SiloError, SiloNotFoundError
from .artwork import PictureRef
from .browse import CONTINUE_WATCHING, LIBRARY, RECENTLY_ADDED, CursorError, ItemsRequest
from .const import DOMAIN, LIBRARY_TYPE_ALIASES
from .coordinator import SilohaConfigEntry, SilohaRuntime, card_title
from .hub import Capability
from .launch import EPISODE, MOVIE, SEASON, SERIES
from .shelf import (
    BACKDROP,
    POSTER,
    POSTER_SIZES,
    STILL_SIZE,
    Art,
    Shelf,
    is_id,
    released_profiles,
    web_address,
)

PAGE_SIZE: Final = 50
#: Id of a list that needs none of its own. An empty id would mean the root.
_ALL: Final = "all"
#: What a library holds, by its type. Other libraries cannot play on a TV.
_LIBRARY_KINDS: Final[dict[str, str | None]] = {
    **dict.fromkeys(LIBRARY_TYPE_ALIASES["movies"], MOVIE),
    **dict.fromkeys(LIBRARY_TYPE_ALIASES["series"], SERIES),
    **dict.fromkeys(LIBRARY_TYPE_ALIASES["mixed"]),
}
_PLAIN_SEASON: Final = re.compile(r"season \d+|specials", re.IGNORECASE)
_CLASSES: Final = {
    MOVIE: MediaClass.MOVIE,
    SERIES: MediaClass.TV_SHOW,
    EPISODE: MediaClass.EPISODE,
}

#: ``address(content_id, image_id)`` returns where the browser loads a picture.
type ImageAddress = Callable[[str, str], str]


@dataclass(frozen=True, slots=True)
class BrowsingProfile:
    """As whom the library is read."""

    profile_id: str
    #: Whether the options release the profile for dashboards.
    is_released: bool


async def async_browsing_profile(
    entry: SilohaConfigEntry, last: tuple[str, str] | None
) -> BrowsingProfile | None:
    """Choose the profile a TV's library is shown as.

    That is who watched there last (account and profile), when the key can read
    their library and the options release it. Otherwise it is the profile that
    the integration works as. None when no key may browse.
    """
    runtime = entry.runtime_data
    hub = runtime.hub
    if runtime.reader is None or not hub.has(Capability.CATALOG):
        return None
    latest = await runtime.reader.latest_profiles()
    released = released_profiles(entry.options, hub.profiles, latest)
    account = str(hub.access(Capability.CATALOG).account.get("id") or "")
    if last is not None and account and last[0] == account and last[1] in released:
        return BrowsingProfile(last[1], True)
    if hub.profile_id is None:
        return None
    return BrowsingProfile(hub.profile_id, hub.profile_id in released)


async def async_browse_image(
    runtime: SilohaRuntime, profile: BrowsingProfile | None, content_id: str, image_id: str | None
) -> tuple[bytes | None, str | None]:
    """Fetch a picture of the media browser. Whatever is wrong, there is none."""
    kind, _, rest = (image_id or "").partition("-")
    size, _, token = rest.partition("-")
    if (
        runtime.pictures is None
        or profile is None
        or not (size.isascii() and size.isdigit() and len(size) <= 5)
    ):
        return None, None
    ref = PictureRef(profile.profile_id, content_id, kind, int(size), token)
    if not ref.is_valid:
        return None, None
    try:
        picture = await runtime.pictures.fetch(ref)
    except SiloError:
        return None, None
    return picture.data, picture.content_type


async def async_browse(
    hass: HomeAssistant,
    entry: SilohaConfigEntry,
    profile: BrowsingProfile | None,
    address: ImageAddress,
    media_type: str | None,
    media_id: str | None,
) -> BrowseMedia:
    """Describe one level of the library."""
    if profile is None or entry.runtime_data.reader is None:
        raise BrowseError(
            translation_domain=DOMAIN,
            translation_key="catalog_unavailable",
            translation_placeholders={"server": entry.title},
        )
    names = await async_get_translations(hass, hass.config.language, "selector", {DOMAIN})
    browser = _Browser(entry, profile, address, names)
    try:
        return await browser.level(media_type, media_id)
    except (SiloNotFoundError, CursorError) as err:
        raise _not_found() from err
    except SiloError as err:
        raise BrowseError(
            translation_domain=DOMAIN,
            translation_key="browse_failed",
            translation_placeholders={"error": str(err)},
        ) from err


def _not_found() -> BrowseError:
    return BrowseError(translation_domain=DOMAIN, translation_key="browse_not_found")


class _Browser:
    """Builds the levels for one request."""

    def __init__(
        self,
        entry: SilohaConfigEntry,
        profile: BrowsingProfile,
        address: ImageAddress,
        names: dict[str, str],
    ) -> None:
        runtime: SilohaRuntime = entry.runtime_data
        assert runtime.reader is not None
        self._title = entry.title
        self._reader = runtime.reader
        self._pictures = runtime.pictures
        self._profile = profile
        self._address = address
        self._names = names
        self._shelf = Shelf(
            self._picture,
            web_address(entry.options, runtime.hub.url),
            # The browser draws its tiles small.
            poster_size=POSTER_SIZES[0],
            backdrop_size=STILL_SIZE,
        )

    def _name(self, key: str) -> str:
        """A word of the browser's own, in Home Assistant's language.

        Home Assistant has no place for such texts. Those of selectors are the
        ones it leaves alone.
        """
        return self._names.get(f"component.{DOMAIN}.selector.media_browser.options.{key}") or key

    def _picture(self, content_id: str, art: Art, size: int) -> str | None:
        ref = PictureRef(self._profile.profile_id, content_id, art.kind, size, art.token)
        if self._pictures is None or not ref.is_valid:
            return None
        self._pictures.remember(ref, art)
        # The profile stays out. Whoever asks gets it as the profile of that time.
        return self._address(content_id, f"{art.kind}-{size}-{art.token}")

    async def level(self, media_type: str | None, media_id: str | None) -> BrowseMedia:
        """The level that a type and an id name."""
        if not media_type and not media_id:
            return await self._root()
        media_id = media_id or ""
        if media_type == SERIES and is_id(media_id):
            return await self._series(media_id)
        if media_type == SEASON:
            series_id, _, number = media_id.rpartition("/")
            if is_id(series_id) and number.isascii() and number.isdigit() and len(number) <= 5:
                return await self._season(series_id, int(number))
        if media_type in (CONTINUE_WATCHING, RECENTLY_ADDED, LIBRARY):
            name, _, page = media_id.partition("/")
            offset, _, cursor = page.partition("/")
            if is_id(name) and (not page or (offset.isascii() and offset.isdigit() and cursor)):
                return await self._list(media_type, name, int(offset[:9] or 0), cursor or None)
        raise _not_found()

    # ----------------------------------------------------------------- folders

    def _folder(self, kind: str, media_id: str, title: str, **fields: Any) -> BrowseMedia:
        return BrowseMedia(
            media_class=MediaClass.DIRECTORY,
            media_content_type=kind,
            media_content_id=media_id,
            title=title,
            can_play=False,
            can_expand=True,
            **fields,
        )

    async def _root(self) -> BrowseMedia:
        folders = []
        if self._profile.is_released:
            # What a person has started says more about them than a library does.
            folders.append(self._folder(CONTINUE_WATCHING, _ALL, self._name("continue_watching")))
        folders.append(self._folder(RECENTLY_ADDED, _ALL, self._name("recently_added")))
        for library in await self._libraries():
            folders.append(self._folder(LIBRARY, library["id"], library["name"]))
        return self._folder(
            "", "", self._title, children=folders, children_media_class=MediaClass.DIRECTORY
        )

    async def _libraries(self) -> list[dict[str, Any]]:
        return [
            library
            for library in await self._reader.libraries(self._profile.profile_id)
            if is_id(library["id"]) and library.get("media_type") in _LIBRARY_KINDS
        ]

    async def _list(self, source: str, name: str, offset: int, cursor: str | None) -> BrowseMedia:
        library_id = kind = None
        title = self._name(source) if source != LIBRARY else ""
        if source == LIBRARY:
            library = next((row for row in await self._libraries() if row["id"] == name), None)
            if library is None:
                raise _not_found()
            library_id, title = name, library["name"]
            kind = _LIBRARY_KINDS[library["media_type"]]
        elif name != _ALL or (source == CONTINUE_WATCHING and not self._profile.is_released):
            raise _not_found()
        page = await self._reader.items(
            self._profile.profile_id,
            ItemsRequest(
                source,
                library_id=library_id,
                media_type=kind,
                sort="title" if source == LIBRARY else "added",
                limit=PAGE_SIZE,
                cursor=cursor,
            ),
            self._shelf,
        )
        children = [child for item in page["items"] if (child := self._item(item)) is not None]
        end = offset + len(page["items"])
        not_shown = 0
        if page["next_cursor"]:
            not_shown = max(0, (page["total"] or 0) - end)
            children.append(
                self._folder(source, f"{name}/{end}/{page['next_cursor']}", self._name("more"))
            )
        return self._folder(
            source,
            name,
            title,
            children=children,
            # Upright pictures, which a folder of mixed titles would not get.
            children_media_class=_CLASSES.get(kind or "", MediaClass.MOVIE),
            not_shown=not_shown,
        )

    # ------------------------------------------------------------------ titles

    def _item(self, item: dict[str, Any], title: str | None = None) -> BrowseMedia | None:
        """A title. None for one that a TV could not play, such as a book."""
        kind = item.get("media_type")
        content_id = item["content_id"]
        if kind not in _CLASSES or not is_id(content_id):
            return None
        images = item.get("images", {})
        thumbnail = images.get(POSTER)
        if title is not None and not item.get("spoiler"):
            # In a season all posters are alike. The frame of an episode that
            # nobody has seen yet could give it away.
            thumbnail = images.get(BACKDROP) or thumbnail
        return BrowseMedia(
            media_class=_CLASSES[kind],
            media_content_type=kind,
            media_content_id=content_id,
            title=title or card_title(item) or content_id,
            can_play=True,
            can_expand=kind == SERIES,
            thumbnail=thumbnail,
        )

    async def _series(self, series_id: str) -> BrowseMedia:
        answer = await self._reader.item(self._profile.profile_id, series_id, self._shelf)
        item = answer["item"]
        if item.get("media_type") != SERIES:
            raise _not_found()
        seasons = []
        for season in answer.get("seasons", ()):
            number = season["season_number"]
            seasons.append(
                BrowseMedia(
                    media_class=MediaClass.SEASON,
                    media_content_type=MediaType.SEASON,
                    media_content_id=f"{series_id}/{number}",
                    title=self._season_title(number, season.get("title")),
                    can_play=False,
                    can_expand=True,
                    thumbnail=season.get("images", {}).get(POSTER),
                )
            )
        return BrowseMedia(
            media_class=MediaClass.TV_SHOW,
            media_content_type=SERIES,
            media_content_id=series_id,
            title=card_title(item) or series_id,
            can_play=True,
            can_expand=True,
            children=seasons,
            children_media_class=MediaClass.SEASON,
            thumbnail=item.get("images", {}).get(POSTER),
        )

    def _season_title(self, number: int, title: str | None = None) -> str:
        # Silo names seasons in English where they have no name of their own.
        if title and not _PLAIN_SEASON.fullmatch(title):
            return title
        return self._name("specials") if number == 0 else f"{self._name('season')} {number}"

    async def _season(self, series_id: str, number: int) -> BrowseMedia:
        episodes = await self._reader.episodes(
            self._profile.profile_id, series_id, number, self._shelf
        )
        children = []
        for episode in episodes:
            name = episode.get("title") or card_title(episode) or episode["content_id"]
            count = episode.get("episode_number")
            if count is not None and episode.get("episode_labels") != "air_date":
                name = f"{count}. {name}"
            child = self._item(episode, name)
            if child is not None:
                children.append(child)
        return BrowseMedia(
            media_class=MediaClass.SEASON,
            media_content_type=MediaType.SEASON,
            media_content_id=f"{series_id}/{number}",
            title=self._season_title(number),
            can_play=False,
            can_expand=True,
            children=children,
            # Frames are wide. The class of episodes would crop them upright.
            children_media_class=MediaClass.VIDEO,
        )
