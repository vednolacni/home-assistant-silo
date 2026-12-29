"""Turn what Silo says about titles into what the library card is sent.

Rows come from several places of Silo's API (the catalog, Home rows, seasons,
a title's detail) and differ in what they carry. Everything here is a pure
function of a row, so the rules can be tested without a server. A field that
Silo does not give, or gives in a form nobody expects, is left out: the card
never sees ``null``, ``""`` or ``[]``. Text is passed on as it is, because only
the card knows how it is drawn.

No link of Silo's leaves this module as part of an answer. Pictures are handed
to ``Shelf.picture``, which returns an address on Home Assistant for them.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
import hashlib
import math
import re
from typing import Any, Final
from urllib.parse import quote

from .catalog import catalog_card
from .const import OPT_DASHBOARD_PROFILES, OPT_KNOWN, OPT_PUBLIC_URL
from .hub import usable_profiles

POSTER: Final = "poster"
BACKDROP: Final = "backdrop"
KINDS: Final = (POSTER, BACKDROP)

#: Widths Silo keeps pictures in. Asking for one of them, not for whatever a
#: card measures, lets cards of similar size share a picture.
POSTER_SIZES: Final = (300, 500, 1000)
DEFAULT_POSTER_SIZE: Final = 500
BACKDROP_SIZE: Final = 1280
#: Stills in a list of episodes are drawn small.
STILL_SIZE: Final = 500
SIZES: Final = frozenset({*POSTER_SIZES, BACKDROP_SIZE})

CAST_LIMIT: Final = 12
#: An id ends up in the path of a request to Silo and of a picture's address.
#: It has to start with a letter or digit, which rules out "." and "..".
ID_PATTERN: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:~-]{0,199}")

_TEXT_FIELDS: Final = (
    "title",
    "media_type",
    "added_at",
    "series_id",
    "series_title",
    "episode_labels",
    "air_date",
    "content_rating",
    "overview",
)
_COUNT_FIELDS: Final = ("season_number", "episode_number")
#: Numbers for which Silo writes 0 when it does not know them.
_POSITIVE_FIELDS: Final = ("year", "runtime", "rating_tmdb", "rating_imdb")
_QUALITY_FIELDS: Final = ("resolution", "hdr", "audio", "audio_channels")
_YOUTUBE_KEY: Final = re.compile(r"[A-Za-z0-9_-]{6,20}")
_VIMEO_KEY: Final = re.compile(r"[0-9]{5,15}")


def is_id(value: Any) -> bool:
    """Whether a value may be used as an id in a path."""
    return isinstance(value, str) and ID_PATTERN.fullmatch(value) is not None


@dataclass(frozen=True, slots=True)
class Art:
    """A picture as Silo links to it."""

    kind: str
    link: str
    thumbhash: str | None = None
    #: Whether it is a frame of the episode itself. None when Silo does not say.
    is_still: bool | None = False

    @property
    def token(self) -> str:
        """Short name of the picture, the same as long as the picture is.

        The query of a link holds its signature and changes with every read.
        """
        return hashlib.sha256(self.link.partition("?")[0].encode()).hexdigest()[:12]


#: ``picture(content_id, art, size)`` returns the address the browser loads.
type PictureAddress = Callable[[str, Art, int], str | None]


@dataclass(frozen=True, slots=True)
class Shelf:
    """What the answers of one request have in common."""

    picture: PictureAddress
    #: Address of Silo's web app, without a trailing slash.
    base_url: str
    poster_size: int = DEFAULT_POSTER_SIZE
    backdrop_size: int = BACKDROP_SIZE


# --------------------------------------------------------------------- options


def protected_profiles(
    profiles: list[dict[str, Any]], latest: list[dict[str, Any]] | None = None
) -> set[str]:
    """Ids of the profiles that have a PIN in either reading."""
    rows = usable_profiles([*profiles, *(latest or ())])
    return {str(row["id"]) for row in rows if row.get("has_pin")}


def choice_record(account: str, chosen: Iterable[Any], protected: set[str]) -> dict[str, Any]:
    """What is stored next to a choice of profiles, see ``released_profiles``."""
    with_pin = protected & {str(profile_id) for profile_id in chosen}
    return {"account": account, "with_pin": sorted(with_pin)}


def released_profiles(
    options: Mapping[str, Any],
    profiles: list[dict[str, Any]],
    latest: list[dict[str, Any]] | None = None,
    *,
    account: str,
    option: str = OPT_DASHBOARD_PROFILES,
) -> set[str]:
    """Ids of the profiles that dashboards may show.

    Until somebody chooses, these are the profiles without a PIN. A key skips
    the PIN, but it says that the profile is private. ``latest`` is a later
    reading of the same profiles: one that has a PIN in either is private.

    ``option`` holds the choice, and next to it is stored what was known then.
    Nothing says that ids are unique across accounts, so a choice counts only
    for the account it was made in; ``account`` is the one of these profiles,
    empty when the server does not tell it. Where only one of the two accounts
    is known, nobody can tell whether the choice was made here, and only what
    both rules allow is released. A chosen profile that got its PIN later stays
    private until somebody chooses it again.
    """
    known = {str(row["id"]) for row in usable_profiles(profiles)}
    if latest is not None:
        known &= {str(row["id"]) for row in usable_profiles(latest)}
    protected = protected_profiles(profiles, latest)
    chosen, record = options.get(option), options.get(OPT_KNOWN[option])
    if chosen is None or not isinstance(record, Mapping):
        return known - protected
    account, made_in = account or "", str(record.get("account") or "")
    if account and made_in and account != made_in:
        return known - protected
    if not isinstance(chosen, (list, tuple, set, frozenset)):
        return set()
    accepted = record.get("with_pin")
    if account == made_in and isinstance(accepted, (list, tuple, set, frozenset)):
        protected -= {str(profile_id) for profile_id in accepted}
    return (known & {str(profile_id) for profile_id in chosen}) - protected


def web_address(options: Mapping[str, Any], server_url: str) -> str:
    """Address under which people open Silo."""
    public = options.get(OPT_PUBLIC_URL)
    if isinstance(public, str) and public.startswith(("http://", "https://")):
        return public.rstrip("/")
    return server_url.rstrip("/")


def open_url(base_url: str, content_id: str) -> str:
    """Address of a title's page in Silo's web app."""
    return f"{base_url}/item/{quote(content_id, safe='')}"


def poster_size(width: int | None) -> int:
    """The narrowest size Silo keeps that is at least as wide as asked for."""
    if width is None:
        return DEFAULT_POSTER_SIZE
    return next((size for size in POSTER_SIZES if size >= width), POSTER_SIZES[-1])


# -------------------------------------------------------------------- pictures


def _flag(row: Mapping[str, Any], name: str) -> bool | None:
    value = row.get(name)
    return value if isinstance(value, bool) else None


def _art(
    row: Mapping[str, Any], kind: str, source: str, is_still: bool | None = False
) -> Art | None:
    link = row.get(f"{source}_url")
    if not isinstance(link, str) or not link:
        return None
    return Art(kind, link, _text(row.get(f"{source}_thumbhash")), is_still)


def _candidates(row: Mapping[str, Any]) -> list[Art]:
    """Pictures a row offers, the best of each kind first."""
    if _kind(row) != "episode":
        found = [_art(row, POSTER, "poster"), _art(row, BACKDROP, "backdrop")]
        return [art for art in found if art is not None]
    # Silo falls back to the episode's still where a poster is missing. A frame
    # squeezed into a poster looks wrong and may give the plot away, so only
    # what is known to be a poster is used as one.
    poster_is_still = _flag(row, "poster_is_episode_still")
    found = [
        _art(row, POSTER, "poster", False) if poster_is_still is False else None,
        _art(row, POSTER, "season_poster"),
        _art(row, POSTER, "series_poster"),
        _art(row, BACKDROP, "still", _flag(row, "still_is_episode_still")),
        _art(row, BACKDROP, "backdrop", _flag(row, "backdrop_is_episode_still")),
        _art(row, BACKDROP, "poster", True) if poster_is_still else None,
        _art(row, BACKDROP, "series_backdrop"),
    ]
    return [art for art in found if art is not None]


def choose_art(row: Mapping[str, Any]) -> dict[str, Art]:
    """The picture of each kind that stands for a row."""
    chosen: dict[str, Art] = {}
    for art in _candidates(row):
        chosen.setdefault(art.kind, art)
    return chosen


def find_art(row: Mapping[str, Any], kind: str, token: str, *, still_allowed: bool) -> Art | None:
    """Find a picture again in a later reading of its title.

    The same picture is best. Another of the kind will do, but a frame of the
    episode never takes the place of a picture that was none: the browser was
    told that there is nothing to hide.
    """
    arts = [art for art in _candidates(row) if art.kind == kind]
    for art in arts:
        if art.token == token:
            return art
    return next((art for art in arts if still_allowed or art.is_still is False), None)


def _images(row: Mapping[str, Any], content_id: str, shelf: Shelf) -> dict[str, str]:
    arts = choose_art(row)
    images: dict[str, str] = {}
    if not is_id(content_id):
        return images
    for kind, size in ((POSTER, shelf.poster_size), (BACKDROP, shelf.backdrop_size)):
        art = arts.get(kind)
        address = shelf.picture(content_id, art, size) if art is not None else None
        if address:
            images[kind] = address
    thumbhash = next((arts[kind].thumbhash for kind in KINDS if kind in images), None)
    if thumbhash:
        images["thumbhash"] = thumbhash
    return images


# ----------------------------------------------------------------------- items


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _texts(value: Any) -> list[str]:
    return [entry for entry in value if _text(entry)] if isinstance(value, list) else []


def _number(value: Any) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def _count(value: Any) -> int | None:
    number = _number(value)
    return int(number) if number is not None and number >= 0 else None


def _object(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _kind(row: Mapping[str, Any]) -> Any:
    return row.get("type") or row.get("media_type")


def _present(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value not in (None, "", [], {})}


def _progress(row: Mapping[str, Any], rollup: Mapping[str, Any]) -> dict[str, Any] | None:
    """How far a title was watched, when it was started."""
    for source in (row, rollup):
        position = _number(source.get("position_seconds"))
        if position is None or position <= 0:
            continue
        duration = _number(source.get("duration_seconds"))
        if duration is None or duration <= 0:
            # A detail may hold only the length of the title, in minutes.
            duration = (_number(row.get("runtime")) or 0) * 60
        if duration > 0:
            return {"position": position, "duration": duration}
    return None


def shape_item(row: Mapping[str, Any], shelf: Shelf, *, full: bool = False) -> dict[str, Any]:
    """Describe a title. ``full`` keeps the whole overview.

    The names are those of the integration's events, see ``catalog_card()``.

    The card relies on this, in lists, details and seasons alike: the poster of
    an episode is never a frame of it. Where Silo does not say, there is no
    poster. Only the backdrop can be a frame, and ``spoiler`` is then set
    unless the profile has started or watched the episode.

    Empty when the row has no id to ask for more by.
    """
    content_id = _text(row.get("content_id"))
    if content_id is None:
        return {}
    card = catalog_card(row)
    item: dict[str, Any] = {"content_id": content_id}
    item.update({key: _text(card.get(key)) for key in _TEXT_FIELDS})
    item.update({key: _count(card.get(key)) for key in _COUNT_FIELDS})
    for key in _POSITIVE_FIELDS:
        number = _number(card.get(key))
        item[key] = number if number is not None and number > 0 else None
    item["genres"] = _texts(card.get("genres"))
    if full:
        item["overview"] = _text(row.get("overview"))

    state, rollup = _object(row.get("user_state")), _object(row.get("user_data"))
    watched = _flag(state, "played")
    if watched is None:
        watched = _flag(rollup, "played")
    # Silo leaves "played" as it is while somebody watches a title again.
    started = row.get("item_source") == "in_progress" or rollup.get("is_in_progress") is True
    progress = _progress(row, rollup) if started or watched is not True else None
    started = started or progress is not None
    item["progress"] = progress
    item["watched"] = watched
    item["favorite"] = _flag(state, "is_favorite")
    media_type = item["media_type"]
    if media_type in ("series", "season"):
        unwatched = _count(state.get("unplayed_count"))
        item["unwatched_count"] = (
            _count(rollup.get("unplayed_count")) if unwatched is None else unwatched
        )
        item["progress"] = None
    overlay = _object(row.get("overlay_summary"))
    item["quality"] = _present({key: _text(overlay.get(key)) for key in _QUALITY_FIELDS})
    item["images"] = _images(row, content_id, shelf)
    if media_type == "episode" and watched is not True and not started and _shows_still(row):
        item["spoiler"] = True
    item["open_url"] = open_url(shelf.base_url, content_id)
    return _present(item)


def _shows_still(row: Mapping[str, Any]) -> bool:
    """Whether a picture of an episode is, or may be, a frame of it."""
    if row.get("poster_is_episode_still") is True or row.get("backdrop_is_episode_still") is True:
        return True
    backdrop = choose_art(row).get(BACKDROP)
    # Silo asks clients to treat a picture of unknown origin as a frame.
    return backdrop is not None and backdrop.is_still is not False


def shape_items(rows: Iterable[Mapping[str, Any]], shelf: Shelf) -> list[dict[str, Any]]:
    """Describe the titles of a list."""
    return [item for item in (shape_item(row, shelf) for row in rows) if item]


def is_next_up(row: Mapping[str, Any]) -> bool:
    """Whether a card of a Home row proposes an episode that was not started."""
    return row.get("item_source") == "next_up"


def shape_detail(row: Mapping[str, Any], shelf: Shelf) -> dict[str, Any]:
    """Describe one title with everything the details dialog shows."""
    item = shape_item(row, shelf, full=True)
    if not item:
        return {}
    return item | _present(
        {
            "tagline": _text(row.get("tagline")),
            "cast": _cast(row.get("cast")),
            "studios": _texts(row.get("studios")),
            "trailer_url": trailer_url(row.get("videos")),
            "versions": _versions(row.get("versions")),
        }
    )


def _cast(value: Any) -> list[dict[str, str]]:
    people = []
    for person in value if isinstance(value, list) else ():
        name = _text(_object(person).get("name"))
        if name:
            people.append(_present({"name": name, "role": _text(person.get("character"))}))
    return people[:CAST_LIMIT]


def trailer_url(videos: Any) -> str | None:
    """Address of a trailer on a public video site.

    Silo names the site and the video's key there, never a link. The address is
    built here, from a key that looks like one.
    """
    trailers = [
        video
        for video in (videos if isinstance(videos, list) else ())
        if isinstance(video, Mapping) and str(video.get("kind")).casefold() == "trailer"
    ]
    trailers.sort(key=lambda video: video.get("is_official") is not True)
    for video in trailers:
        site, key = str(video.get("site")).casefold(), video.get("site_key")
        if not isinstance(key, str):
            continue
        if site == "youtube" and _YOUTUBE_KEY.fullmatch(key):
            return f"https://www.youtube.com/watch?v={key}"
        if site == "vimeo" and _VIMEO_KEY.fullmatch(key):
            return f"https://vimeo.com/{key}"
    return None


def _versions(value: Any) -> list[str]:
    """Files of a title as short texts. File names and paths stay out."""
    texts = []
    for version in value if isinstance(value, list) else ():
        version = _object(version)
        codecs = (_text(version.get(name)) for name in ("codec_video", "codec_audio"))
        parts = [
            _text(version.get("resolution")),
            "HDR" if version.get("hdr") is True else None,
            *(codec.upper() if codec else None for codec in codecs),
        ]
        texts.append(" ".join(part for part in parts if part))
    return list(dict.fromkeys(text for text in texts if text))


def shape_season(row: Mapping[str, Any], shelf: Shelf) -> dict[str, Any]:
    """Describe a season of a series. Empty when it has no number."""
    number = _count(row.get("season_number"))
    if number is None:
        return {}
    content_id = _text(row.get("content_id"))
    return _present(
        {
            "season_number": number,
            "title": _text(row.get("title")),
            "episode_count": _count(row.get("episode_count")),
            "watched_count": _count(_object(row.get("user_data")).get("watched_count")),
            "images": _images(row, content_id, shelf) if content_id else None,
        }
    )


def shape_episode(row: Mapping[str, Any], series_id: str, shelf: Shelf) -> dict[str, Any]:
    """Describe an episode in the list of its season.

    Such a row does not say what it is. Without ``user_data`` the profile never
    touched the episode, which Silo's documentation counts as unwatched.
    """
    rollup = _object(row.get("user_data"))
    return shape_item(
        {
            **row,
            "type": "episode",
            "series_id": series_id,
            "user_data": {**rollup, "played": rollup.get("played") is True},
        },
        shelf,
    )


def shape_library(row: Mapping[str, Any]) -> dict[str, Any]:
    """Describe a library. Empty when it has no id."""
    library_id = _text(row.get("id"))
    if library_id is None:
        return {}
    return _present(
        {
            "id": library_id,
            "name": _text(row.get("name")) or library_id,
            "media_type": _text(row.get("type")),
        }
    )
