"""Serve the dashboard cards and have the frontend load them.

The cards are plain JavaScript modules in ``frontend/``. They are served under
an address that names their contents, so a browser may keep them for good and
still gets every module anew after an update.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import re
from typing import Final

from aiohttp.web import HTTPFound
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

FRONTEND_DIR: Final = Path(__file__).parent / "frontend"
#: No segment may be called ``static``, ``frontend_latest`` or ``frontend_es5``:
#: the service worker of older releases never refreshes files below those.
URL_BASE: Final = f"/{DOMAIN}_frontend"
ENTRY_MODULE: Final = "silomatic-cards.js"
#: Leads to the entry module of the installed version. It is for people who add
#: the cards as a dashboard resource by hand, where the address has to last.
RESOURCE_URL: Final = f"{URL_BASE}/{ENTRY_MODULE}"

#: Address of the entry module that the frontend was told to load.
DATA_ENTRY_URL: HassKey[str] = HassKey(f"{DOMAIN}_cards_entry_url")


def _contents_hash(folder: Path) -> str:
    """Hash the names and contents of all files in the folder."""
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        contents = path.read_bytes()
        # The length keeps a file's end and the next one's name apart.
        digest.update(f"{path.relative_to(folder).as_posix()}\0{len(contents)}\0".encode())
        digest.update(contents)
    return digest.hexdigest()[:8]


async def async_register_cards(hass: HomeAssistant) -> str | None:
    """Serve the cards and add their entry module to every page.

    Returns the address of the entry module, or None when there is no frontend
    to show them. Only the first call does the work.
    """
    if (known := hass.data.get(DATA_ENTRY_URL)) is not None:
        return known
    if hass.http is None or "frontend" not in hass.config.components:
        _LOGGER.debug("Home Assistant runs without its frontend, so no cards are served")
        return None

    # Imported here, because neither is needed where nothing is shown.
    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    version = (await async_get_integration(hass, DOMAIN)).version
    try:
        contents = await hass.async_add_executor_job(_contents_hash, FRONTEND_DIR)
    except OSError as err:
        # The integration works without its cards.
        _LOGGER.warning("The dashboard cards could not be read: %s", err)
        return None
    tag = re.sub(r"[^\w.-]", "_", f"{version or '0'}-{contents}", flags=re.ASCII)
    entry_url = f"{URL_BASE}/{tag}/{ENTRY_MODULE}"

    # Another call may have come this far while this one waited.
    if (known := hass.data.get(DATA_ENTRY_URL)) is not None:
        return known
    hass.data[DATA_ENTRY_URL] = entry_url
    await hass.http.async_register_static_paths(
        [StaticPathConfig(f"{URL_BASE}/{tag}", str(FRONTEND_DIR), cache_headers=True)]
    )
    # Not the default, which is permanent: browsers would keep the old target.
    hass.http.register_redirect(RESOURCE_URL, entry_url, redirect_exc=HTTPFound)
    add_extra_js_url(hass, entry_url)
    _LOGGER.debug("Dashboard cards are loaded from %s", entry_url)
    return entry_url
