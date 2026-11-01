"""`open_api`: a daemon with a logged-in panel session, for the settings API tests.

The daemon comes from `make_daemon` (Linux only, as are the tests that use `open_api`), so it is
imported where the fixture runs: this conftest also loads for the neutral tests of this directory
on Windows.
"""

import itertools
import json
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiohttp
import pytest
from structlog.testing import capture_logs

from tests.helpers.clock import FakeClock
from zerknij.app import Daemon

if TYPE_CHECKING:
    from tests.settings.test_access import Panel, Reply


@dataclass
class Api:
    """A panel session on a running daemon: every request carries the cookie and the header."""

    panel: "Panel"
    cookie: str
    session: dict[str, str]
    logs: list[MutableMapping[str, Any]]

    @property
    def daemon(self) -> Daemon:
        return self.panel.daemon

    async def get(self, path: str) -> "Reply":
        return await self.panel.request("GET", path, cookie=self.cookie, headers=self.session)

    async def post(self, path: str, body: Any) -> "Reply":
        return await self.send("POST", path, body)

    async def put(self, path: str, body: Any) -> "Reply":
        return await self.send("PUT", path, body)

    async def send(self, method: str, path: str, body: Any) -> "Reply":
        headers = {"Origin": self.panel.origin, "Content-Type": "application/json", **self.session}
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        return await self.panel.request(
            method, path, cookie=self.cookie, headers=headers, body=data
        )

    async def json(self, path: str) -> Any:
        reply = await self.get(path)
        assert reply.status == 200, reply.text
        return reply.json()


OpenApi = Callable[..., Awaitable[Api]]


@pytest.fixture
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """`ZERKNIJ_CONFIG_DIR` (where the daemon's `config.yaml` and `secrets.yaml` are)."""
    directory = tmp_path / "config"
    directory.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(directory))
    return directory


@pytest.fixture
async def open_api(tmp_path: Path, config_dir: Path) -> AsyncIterator[OpenApi]:
    """Starts a daemon (`make_daemon` keywords) and logs a panel session in; stops them after."""
    from tests.settings.test_access import Panel
    from tests.test_app import NO_BUS, make_daemon

    daemons: list[Daemon] = []
    numbers = itertools.count()
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as http:
        with capture_logs() as logs:

            async def open_(**kwargs: Any) -> Api:
                clock = FakeClock()
                daemon = make_daemon(
                    NO_BUS,
                    tmp_path / f"state-{next(numbers)}.db",
                    clock=clock,
                    state_dir=tmp_path / "state",
                    **kwargs,
                )
                await daemon.start()
                daemons.append(daemon)
                panel = Panel(daemon, clock, http)
                cookie, session = await panel.session()
                return Api(panel, cookie, session, logs)

            try:
                yield open_
            finally:
                for daemon in reversed(daemons):
                    await daemon.stop()
