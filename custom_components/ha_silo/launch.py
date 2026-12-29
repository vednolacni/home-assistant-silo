"""Start a title in Silo's app on a TV, through what already controls the TV.

Silo has no way to tell an idle app to play something. Its apps for Android TV,
Apple TV and Roku open a link instead, and Home Assistant's integrations for
those TVs can hand one over. This module knows how, for each of them. It builds
the call and nothing else: it does not import Home Assistant, so the rules can
be tested in full.

This is the only place where such a link is made. An id comes from an
automation or from a browser, and one of the four ways ends in the shell of the
TV, so an id that does not look like one never gets into a link.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import ipaddress
import re
from typing import Any, Final

from .const import OPT_LAUNCHERS

ANDROID_TV_REMOTE: Final = "androidtv_remote"
ANDROID_DEBUG_BRIDGE: Final = "androidtv"
APPLE_TV: Final = "apple_tv"
ROKU: Final = "roku"
#: Integrations whose media players can open a link in an app.
INTEGRATIONS: Final = (ANDROID_TV_REMOTE, ANDROID_DEBUG_BRIDGE, APPLE_TV, ROKU)

#: Name of Silo's app for Android TV in Android's package manager.
ANDROID_PACKAGE: Final = "org.siloserver.silo"
#: The app opens this link by playing the title. The others show its page.
LINK: Final = "silo://play/{content_id}"

MOVIE: Final = "movie"
EPISODE: Final = "episode"
SERIES: Final = "series"
SEASON: Final = "season"
#: Titles that play by themselves, so their own id is what the TV is sent.
PLAYABLE: Final = (MOVIE, EPISODE)
#: Titles that stand for the episode to play next.
CONTAINERS: Final = (SERIES, SEASON)

#: What an id may be made of. It has to start with a letter or digit, so it can
#: neither be a path nor an option of a command.
_CONTENT_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_LINK: Final = re.compile(r"silo://(?:play|item)/(.*)", re.DOTALL)
#: Ids of Roku apps are numbers, or words such as "dev".
_ROKU_APP: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

#: Platforms of Silo's TV apps as sessions name them.
_TV_PLATFORMS: Final = frozenset(
    {"android-tv", "androidtv", "android_tv", "tvos", "appletv", "roku", "firetv", "fire-tv"}
)


class InvalidContentIdError(ValueError):
    """The id is not one that Silo could have given out."""


class UnknownLauncherError(ValueError):
    """Nothing is known about how to open a link through this integration."""


class MissingAppIdError(ValueError):
    """A Roku needs the id under which Silo's app is installed on it."""


@dataclass(frozen=True, slots=True)
class Launcher:
    """What opens Silo's app on the TV of one playback device."""

    entity_id: str
    #: Id of Silo's app. Only a Roku has it.
    app_id: str | None = None


@dataclass(frozen=True, slots=True)
class LaunchCall:
    """An action of Home Assistant and what it is called with."""

    domain: str
    service: str
    entity_id: str
    data: dict[str, Any]


def parse_content_id(value: str) -> str:
    """Take the id out of what somebody asks to be played.

    That is the id itself, or a link of Silo's apps that holds it. Raises
    ``InvalidContentIdError`` for everything else.
    """
    text = value.strip() if isinstance(value, str) else ""
    if link := _LINK.fullmatch(text):
        text = link[1]
    return _checked(text)


def is_content_id(value: Any) -> bool:
    """Whether a TV can be sent this id. The library card has the same rule."""
    return isinstance(value, str) and _CONTENT_ID.fullmatch(value) is not None


def _checked(content_id: Any) -> str:
    if not is_content_id(content_id):
        raise InvalidContentIdError("not a content id")
    return content_id


def is_app_id(value: Any) -> bool:
    """Whether a value can be the id of an app on a Roku."""
    return isinstance(value, str) and _ROKU_APP.fullmatch(value) is not None


def build_call(
    integration: str, launcher: Launcher, content_id: str, media_type: str | None = None
) -> LaunchCall:
    """Describe the action that makes a TV play a title.

    ``integration`` is the one the launcher's entity belongs to. ``media_type``
    is what the title is; only a Roku is told.
    """
    # Checked again, although the caller has it from ``parse_content_id`` or
    # from Silo: this is the last place before the id becomes part of a link.
    link = LINK.format(content_id=_checked(content_id))
    if integration in (ANDROID_TV_REMOTE, APPLE_TV):
        return _play_media(launcher, "url", link)
    if integration == ANDROID_DEBUG_BRIDGE:
        # The action takes one text, which the shell on the TV takes apart. The
        # quotes are for that shell. An id cannot hold one, so none can end
        # early. The package is named so that no other app can answer the link.
        command = f"am start -a android.intent.action.VIEW -d '{link}' {ANDROID_PACKAGE}"
        return LaunchCall(
            ANDROID_DEBUG_BRIDGE, "adb_command", launcher.entity_id, {"command": command}
        )
    if integration == ROKU:
        if not is_app_id(launcher.app_id):
            raise MissingAppIdError("no app id")
        extra = {"content_id": content_id}
        if media_type in PLAYABLE:
            extra["media_type"] = str(media_type)
        return _play_media(launcher, "app", str(launcher.app_id), extra)
    raise UnknownLauncherError(integration)


def _play_media(
    launcher: Launcher, kind: str, media_id: str, extra: dict[str, Any] | None = None
) -> LaunchCall:
    data: dict[str, Any] = {"media_content_type": kind, "media_content_id": media_id}
    if extra is not None:
        data["extra"] = extra
    return LaunchCall("media_player", "play_media", launcher.entity_id, data)


# -------------------------------------------------------------------- pairings


def read_launchers(options: Mapping[str, Any]) -> dict[str, Launcher]:
    """The paired playback devices by their id. What cannot be read is left out."""
    stored = options.get(OPT_LAUNCHERS)
    launchers: dict[str, Launcher] = {}
    for device_id, row in stored.items() if isinstance(stored, Mapping) else ():
        entity_id = row.get("entity_id") if isinstance(row, Mapping) else None
        if not device_id or not isinstance(entity_id, str) or not entity_id:
            continue
        app_id = row.get("app_id")
        launchers[str(device_id)] = Launcher(entity_id, app_id if is_app_id(app_id) else None)
    return launchers


def store_launcher(
    options: Mapping[str, Any], device_id: str, launcher: Launcher | None
) -> dict[str, Any]:
    """Options with one pairing set, or removed with ``None``."""
    changed = dict(options)
    stored = options.get(OPT_LAUNCHERS)
    rows = dict(stored) if isinstance(stored, Mapping) else {}
    rows.pop(device_id, None)
    if launcher is not None:
        row = {"entity_id": launcher.entity_id}
        if launcher.app_id:
            row["app_id"] = launcher.app_id
        rows[device_id] = row
    if rows:
        changed[OPT_LAUNCHERS] = rows
    else:
        changed.pop(OPT_LAUNCHERS, None)
    return changed


def is_tv(platform: str | None) -> bool:
    """Whether a playback device runs one of Silo's TV apps."""
    return (platform or "").strip().casefold() in _TV_PLATFORMS


def _address(value: Any) -> str | None:
    """An IP address in one spelling, None for a host name or anything else."""
    try:
        address = ipaddress.ip_address(str(value or "").strip().strip("[]"))
    except ValueError:
        return None
    mapped = getattr(address, "ipv4_mapped", None)
    return str(mapped or address)


def suggest_host(client_address: str | None, hosts: Iterable[tuple[str, Any]]) -> str | None:
    """Which of the TVs is the one a playback device was last seen at.

    ``hosts`` are names of TVs with their addresses. Only one match says
    anything: behind a proxy every device has the same address.
    """
    wanted = _address(client_address)
    if wanted is None:
        return None
    found = [name for name, host in hosts if _address(host) == wanted]
    return found[0] if len(found) == 1 else None
