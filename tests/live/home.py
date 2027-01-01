"""A Home Assistant that starts from nothing, with ha-silo set up in it.

It runs in a process of its own, as it does at home, and is spoken to the way
its own app does. So its real setup form, its real frontend and its real log are
part of what the tests see.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
from pathlib import Path
import re
import secrets
import shutil
import sys
import time
from typing import Any, Final

import aiohttp

from tests.fake_silo import FakeSilo

INTEGRATION: Final = Path(__file__).resolve().parents[2] / "custom_components" / "ha_silo"
PORT: Final = 8123
#: Seconds for the first start, in which Home Assistant installs what it needs.
START_TIME: Final = 240

#: The parts that shape the pages with the cards. Everything else only takes time.
CONFIGURATION: Final = """\
config:
frontend:
history:
logbook:

logger:
  default: warning
  logs:
    custom_components.ha_silo: info

input_boolean:
  evening:
    name: Evening
  tv:
    name: TV

input_text:
  chosen:
    name: Chosen

script:
  choose:
    alias: Choose
    mode: queued
    sequence:
      - action: input_text.set_value
        target:
          entity_id: input_text.chosen
        data:
          value: "{{ title }}"
"""

_LOG_LINE: Final = re.compile(r"^\S+ \S+ (WARNING|ERROR|CRITICAL) \(.*?\) \[(.*?)\] (.*)$")
#: Said about every custom integration.
_UNTESTED: Final = "has not been tested by Home Assistant"


class Home:
    """One running Home Assistant and the way to talk to it."""

    def __init__(self, folder: Path) -> None:
        """Choose the configuration folder. ``start()`` does the rest."""
        self.folder = folder
        self.url = f"http://127.0.0.1:{PORT}"
        #: What the app keeps in the browser to stay signed in.
        self.tokens: dict[str, Any] = {}
        self.version = ""
        self.log = folder / "log.txt"
        self._read = 0
        self._process: asyncio.subprocess.Process | None = None
        self._session: aiohttp.ClientSession | None = None
        self._ids = itertools.count(1)

    # ------------------------------------------------------------- lifecycle

    async def start(self) -> None:
        """Start Home Assistant and create its first user."""
        shutil.copytree(
            INTEGRATION,
            self.folder / "custom_components" / INTEGRATION.name,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        (self.folder / "configuration.yaml").write_text(CONFIGURATION, "utf-8")
        self._session = aiohttp.ClientSession()
        with self.log.open("wb") as output:
            self._process = await asyncio.create_subprocess_exec(
                *(sys.executable, "-m", "homeassistant", "--config", str(self.folder)),
                "--log-no-color",
                # Not from this repository, or Python would find the integration here.
                cwd=self.folder,
                stdout=output,
                stderr=asyncio.subprocess.STDOUT,
            )
        await self._wait(self._answers, "Home Assistant to answer")
        await self._create_user()
        await self._wait(self._runs, "Home Assistant to run")
        self.version = (await self.ask("GET", "/api/config"))["version"]

    async def stop(self) -> None:
        """Stop Home Assistant the way a service manager does."""
        if self._process is not None and self._process.returncode is None:
            self._process.terminate()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._process.wait(), 60)
            if self._process.returncode is None:
                self._process.kill()
        if self._session is not None:
            await self._session.close()

    async def _wait(self, condition: Any, what: str) -> None:
        deadline = time.monotonic() + START_TIME
        while not await condition():
            assert self._process is not None
            if self._process.returncode is not None:
                raise AssertionError(f"Home Assistant stopped:\n{self.log.read_text('utf-8')}")
            if time.monotonic() > deadline:
                raise AssertionError(f"waited for {what}:\n{self.log.read_text('utf-8')}")
            await asyncio.sleep(0.5)

    async def _answers(self) -> bool:
        try:
            await self.ask("GET", "/api/onboarding")
        except (aiohttp.ClientError, AssertionError):
            return False
        return True

    async def _runs(self) -> bool:
        return (await self.ask("GET", "/api/config"))["state"] == "RUNNING"

    async def _create_user(self) -> None:
        """Go through the steps of a new installation."""
        client_id = f"{self.url}/"
        user = {
            "client_id": client_id,
            "name": "Marta",
            "username": "marta",
            "password": secrets.token_urlsafe(),
            "language": "en",
        }
        code = (await self.ask("POST", "/api/onboarding/users", user))["auth_code"]
        assert self._session is not None
        form = {"client_id": client_id, "code": code, "grant_type": "authorization_code"}
        async with self._session.post(f"{self.url}/auth/token", data=form) as response:
            assert response.status == 200, await response.text()
            tokens = await response.json()
        self.tokens = {
            **tokens,
            "hassUrl": self.url,
            "clientId": client_id,
            "expires": int(time.time() + tokens["expires_in"]) * 1000,
        }
        await self.ask("POST", "/api/onboarding/core_config", {})
        await self.ask("POST", "/api/onboarding/analytics", {})
        where = {"client_id": client_id, "redirect_uri": f"{client_id}?auth_callback=1"}
        await self.ask("POST", "/api/onboarding/integration", where)

    # --------------------------------------------------------------- talking

    async def ask(self, method: str, path: str, body: Any = None) -> Any:
        """Call the REST API and return its answer."""
        assert self._session is not None
        token = self.tokens.get("access_token")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with self._session.request(
            method, f"{self.url}{path}", json=body, headers=headers
        ) as response:
            assert response.status < 400, f"{method} {path}: {response.status}"
            return await response.json()

    async def command(self, kind: str, **fields: Any) -> Any:
        """Send one command on a connection of its own and return the result."""
        assert self._session is not None
        async with self._session.ws_connect(f"{self.url}/api/websocket") as socket:
            await socket.receive_json()
            await socket.send_json({"type": "auth", "access_token": self.tokens["access_token"]})
            assert (await socket.receive_json())["type"] == "auth_ok"
            number = next(self._ids)
            await socket.send_json({"id": number, "type": kind, **fields})
            answer = await socket.receive_json()
        assert answer["success"], answer
        return answer["result"]

    async def call(self, action: str, **data: Any) -> None:
        """Run an action such as ``input_boolean.turn_on``."""
        await self.ask("POST", f"/api/services/{action.replace('.', '/')}", data)

    async def state(self, entity_id: str) -> str | None:
        """State of an entity, if there is one of that name."""
        rows = await self.ask("GET", "/api/states")
        return next((row["state"] for row in rows if row["entity_id"] == entity_id), None)

    async def wait_for_state(self, entity_id: str, state: str, within: float = 20) -> None:
        """Wait until an entity has a state."""
        deadline = time.monotonic() + within
        while (found := await self.state(entity_id)) != state:
            assert time.monotonic() < deadline, f"{entity_id} is {found}, not {state}"
            await asyncio.sleep(0.1)

    async def add_silo(self, silo: FakeSilo) -> None:
        """Fill in the setup form of ha-silo, as somebody with an administrator key does."""
        flow = "/api/config/config_entries/flow"
        step = await self.ask("POST", flow, {"handler": "ha_silo"})
        answers: dict[str, dict[str, Any]] = {
            "user": {"url": silo.url, "api_key": silo.add_key(label="administrator")},
            "monitor_key": {"create_monitor_key": True},
            "profile": {"profile_id": silo.profiles[silo.owner["id"]][0]["id"]},
        }
        asked = []
        while step["type"] == "form":
            assert not step["errors"], step["errors"]
            asked.append(step["step_id"])
            fields = {field["name"] for field in step["data_schema"]}
            assert answers[step["step_id"]].keys() <= fields
            step = await self.ask("POST", f"{flow}/{step['flow_id']}", answers[step["step_id"]])
        assert step["type"] == "create_entry", step
        assert asked == list(answers)

    async def add_dashboard(self, path: str, config: dict[str, Any]) -> None:
        """Create a dashboard as the settings page does, and put cards on it."""
        fields = {"url_path": path, "title": "Silo", "mode": "storage"}
        await self.command("lovelace/dashboards/create", **fields)
        await self.command("lovelace/config/save", url_path=path, config=config)

    # ------------------------------------------------------------ complaints

    async def repairs(self) -> list[dict[str, Any]]:
        """What the repairs page says about ha-silo."""
        issues = (await self.command("repairs/list_issues"))["issues"]
        return [issue for issue in issues if "silo" in json.dumps(issue).lower()]

    def complaints(self) -> list[str]:
        """What the log says against ha-silo since the last time somebody asked."""
        new = self.log.read_bytes()[self._read :]
        # The last line may still be on its way.
        new = new[: new.rfind(b"\n") + 1]
        self._read += len(new)
        found = []
        for line in new.decode("utf-8", errors="replace").splitlines():
            match = _LOG_LINE.match(line)
            if match and "ha_silo" in f"{match[2]} {match[3]}" and _UNTESTED not in match[3]:
                found.append(line)
        return found
