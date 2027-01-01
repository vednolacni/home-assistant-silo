"""A real Home Assistant, a browser that looks at it, and a Silo made of paper.

The other tests know the cards and the integration apart from each other. These
see both at work in Home Assistant's own app, which changes every month:

    python -m pip install homeassistant -r requirements_live.txt
    python -m playwright install chromium
    pytest tests/live

Home Assistant starts once for all tests, on port 8123 of this machine and with
an empty configuration in a temporary folder. The Silo server it is connected to
is ``tests/fake_silo.py``, in the process of the tests. So a test lets somebody
watch a film, and looks at what the page makes of it.

A screenshot of every test, the log and the repairs of Home Assistant and the
console of the browser are kept in the folder ``live-artifacts``, and a trace of
every test that failed. ``playwright show-trace`` opens it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Generator
import json
from pathlib import Path
import shutil
import struct
from typing import Any, Final
import zlib

from playwright.async_api import Browser, Page, async_playwright, expect
import pytest
import pytest_asyncio

from tests.core import library_samples as samples
from tests.fake_silo import FakeSilo, lifecycle
from tests.live.home import Home

MARTA: Final = "media_player.ha_silo_marta"
TV: Final = "media_player.ha_silo_living_room_tv"
LIBRARY: Final = "event.ha_silo_library"

NOW: Final = "ha-silo-now-playing-card"
WHO: Final = "ha-silo-who-is-watching-card"
SHELF: Final = "ha-silo-library-card"

#: Width in pixels of every poster here.
POSTER_WIDTH: Final = 200
#: Size of a phone held upright.
PHONE: Final = {"width": 390, "height": 844}

BOARD: Final = "silo-check"
_NOW: Final = {
    "type": f"custom:{NOW}",
    "entity": MARTA,
    "power_entity": "input_boolean.tv",
    "show_message": True,
    "show_technical": True,
}
_WHO: Final = {"type": f"custom:{WHO}", "title": "Watching"}
_SHELF: Final = {
    "type": f"custom:{SHELF}",
    "entity": LIBRARY,
    "title": "New",
    "show_search": True,
    "script": "script.choose",
}
_TEXT: Final = {"type": "markdown", "content": "Always here"}
_SHY: Final = [
    {"type": f"custom:{NOW}", "entity": MARTA, "idle": "hide"},
    {"type": f"custom:{WHO}", "empty": "hide"},
    _TEXT,
]
VIEWS: Final = [
    {"path": "plain", "title": "Plain", "cards": [_NOW, _WHO, _SHELF]},
    {"path": "shy", "title": "Shy", "cards": _SHY},
    {
        "path": "nested",
        "title": "Nested",
        "cards": [
            {
                "type": "vertical-stack",
                "cards": [_NOW, {"type": "horizontal-stack", "cards": [_WHO, _SHELF]}],
            },
            {
                "type": "conditional",
                "conditions": [
                    {"condition": "state", "entity": "input_boolean.evening", "state": "on"}
                ],
                "card": _NOW,
            },
        ],
    },
    {
        "path": "sections",
        "title": "Sections",
        "type": "sections",
        "sections": [
            {"type": "grid", "cards": [_NOW, _WHO, _SHELF]},
            {"type": "grid", "cards": _SHY},
        ],
    },
    {
        "path": "workshop",
        "title": "Workshop",
        "type": "sections",
        "sections": [{"type": "grid", "cards": [_SHELF]}],
    },
]

expect.set_options(timeout=20_000)

_FAILED: Final = pytest.StashKey[bool]()


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add the choice of the browser."""
    parser.addoption("--browser", default="chromium", choices=("chromium", "firefox", "webkit"))


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item: pytest.Item) -> Generator[None, Any, Any]:
    """Remember what became of a test, for the fixture that cleans up after it."""
    report = yield
    item.stash[_FAILED] = item.stash.get(_FAILED, False) or report.failed
    return report


@pytest.fixture(scope="session")
def artifacts(pytestconfig: pytest.Config) -> Path:
    """Folder for everything somebody may want to look at afterwards."""
    folder = pytestconfig.rootpath / "live-artifacts"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    return folder


def picture(width: int, height: int, colour: tuple[int, int, int]) -> bytes:
    """A PNG of one colour, which a browser can really show."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    rows = (b"\0" + bytes(colour) * width) * height
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    body = chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + body


def add_pictures(silo: FakeSilo, item: dict[str, Any]) -> None:
    """Give a title a poster and a backdrop, in a colour of its own."""
    content_id = item["content_id"]
    shade = zlib.crc32(content_id.encode())
    colour = (64 + shade % 128, 64 + (shade >> 8) % 128, 64 + (shade >> 16) % 128)
    for kind, width, height in (("poster", POSTER_WIDTH, 300), ("backdrop", 320, 180)):
        data = picture(width, height, colour)
        item[f"{kind}_url"] = silo.add_artwork(f"{content_id}/{kind}", data, "image/png")


async def start_film(silo: FakeSilo, **fields: Any) -> dict[str, Any]:
    """Let Marta begin to watch "Granite Tide" on the TV."""
    session = silo.add_session(
        device_id="tv-1",
        device_platform="android-tv",
        client_name="Silo for Android TV",
        media_item_id=samples.MOVIE,
        poster_url=silo.items[samples.MOVIE]["poster_url"],
        position_seconds=600.0,
        **fields,
    )
    await lifecycle(silo, "started", session)
    return session


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def silo() -> AsyncIterator[FakeSilo]:
    """A Silo server with two profiles, a TV and a small library."""
    async with FakeSilo() as silo:
        silo.add_profile("Ines")
        silo.add_device("Living room TV", device_id="tv-1", platform="android-tv")
        samples.fill(silo)
        for item in silo.items.values():
            add_pictures(silo, item)
        yield silo
    assert not silo.crashes


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def home(
    silo: FakeSilo, artifacts: Path, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[Home]:
    """Home Assistant, with ha-silo set up and a dashboard full of cards."""
    home = Home(tmp_path_factory.mktemp("home"))
    try:
        await home.start()
        await home.add_silo(silo)
        await home.wait_for_state(MARTA, "idle")
        await silo.wait_until(
            lambda: any({"sessions", "catalog"} <= set(it.subscribed) for it in silo.open_sockets),
            within=30,
            what="live updates",
        )
        await home.add_dashboard(BOARD, {"views": VIEWS})
        yield home
        issues = await home.command("repairs/list_issues")
        (artifacts / "repairs.json").write_text(json.dumps(issues, indent=2), "utf-8")
    finally:
        await home.stop()
        shutil.copy(home.log, artifacts / "home-assistant.log")


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def browser(pytestconfig: pytest.Config) -> AsyncIterator[Browser]:
    """The browser all tests share."""
    async with async_playwright() as playwright:
        browser = await getattr(playwright, pytestconfig.getoption("--browser")).launch()
        yield browser
        await browser.close()


@pytest_asyncio.fixture(loop_scope="session")
async def page(
    request: pytest.FixtureRequest, browser: Browser, home: Home, silo: FakeSilo, artifacts: Path
) -> AsyncIterator[Page]:
    """A new page, signed in. Nobody is watching anything.

    Afterwards neither the page nor Home Assistant may have a complaint about ha-silo.
    """
    context = await browser.new_context(
        base_url=home.url,
        locale="en-US",
        viewport={"width": 1280, "height": 1000},
        service_workers="block",
        storage_state={
            "cookies": [],
            "origins": [
                {
                    "origin": home.url,
                    "localStorage": [{"name": "hassTokens", "value": json.dumps(home.tokens)}],
                }
            ],
        },
    )
    await context.tracing.start(screenshots=True, snapshots=True)
    page = await context.new_page()
    said: list[str] = []
    page.on("pageerror", lambda error: said.append(f"uncaught: {error.stack or error}"))
    page.on(
        "console", lambda it: said.append(f"{it.type}: {it.text} ({it.location.get('url', '')})")
    )
    # Whoever hears nothing at all finds nothing wrong either.
    await page.evaluate("console.debug('listening')")
    yield page

    name = request.node.name
    wrong: list[Any] = ["It did not get as far as the checks."]
    try:
        await page.screenshot(path=artifacts / f"{name}.png")
        silo.clear_faults()
        for session in list(silo.sessions.values()):
            await lifecycle(silo, "stopped", session)
        silo.commands.clear()
        await home.wait_for_state(MARTA, "idle")
        bad = ("error", "warning", "uncaught")
        wrong = [it for it in said if it.startswith(bad) and ("ha-silo" in it or "ha_silo" in it)]
        wrong += [*home.complaints(), *await home.repairs()]
        if not any("listening" in it for it in said):
            wrong.append("The console was not heard.")
    finally:
        # The way there is of interest no matter whether the test or a check failed.
        failed = bool(wrong) or request.node.stash.get(_FAILED, False)
        await context.tracing.stop(path=artifacts / f"{name}.zip" if failed else None)
        await context.close()
        with (artifacts / "console.txt").open("a", encoding="utf-8") as console:
            console.write("\n".join([f"=== {name}", *said, ""]))
    assert not wrong
