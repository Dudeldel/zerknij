"""The browser wizard (plan S21): load the extension, show the token, wait for it to connect."""

from pathlib import Path
from typing import Any

import aiohttp
import pytest

from tests.helpers.clock import FakeClock
from tests.helpers.extension import connect_extension
from tests.helpers.setup_context import setup_context
from tests.helpers.wait import wait_until
from tests.settings import conftest as settings_fixtures
from tests.settings.conftest import Api, OpenApi
from tests.settings.test_access import Reply
from tests.test_app import TOKEN
from zerknij import paths
from zerknij.api.setup_steps import (
    ADDRESS_LABEL,
    TOKEN_BUTTON,
    TOKEN_LABEL,
    missing_extension_dir,
    show_api_token,
)
from zerknij.core.checks import Check, check_to_json
from zerknij.core.clock import TZ
from zerknij.core.events import EventBus
from zerknij.core.i18n import Message
from zerknij.core.setup import ActionStep, CopyValue, InfoStep, WaitOutcome, WaitStep
from zerknij.modules.browser import MODULE
from zerknij.modules.browser.config import BrowserConfig
from zerknij.modules.browser.hub import BrowserHub
from zerknij.modules.browser.setup import BROWSER_SETUP, load_values, wait_connected
from zerknij.settings.api import SCHEMA_PATH

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


SETUP = "/api/v1/settings/setup/browser"

config_dir = settings_fixtures.config_dir
open_api = settings_fixtures.open_api


class FakeHub(BrowserHub):
    """A Chrome hub whose connection is set by the test (no socket)."""

    def __init__(self, *, connected: bool) -> None:
        clock = FakeClock()
        super().__init__(clock=clock, browser=BrowserConfig(), events=EventBus(clock))
        self.is_connected = connected
        self._version = "0.1.0"

    @property
    def connected(self) -> bool:
        return self.is_connected


def test_wizard_steps() -> None:
    assert MODULE.setup is BROWSER_SETUP
    assert BROWSER_SETUP.steps == (
        InfoStep("load", values=load_values),
        ActionStep("token", show_api_token, button=TOKEN_BUTTON),
        WaitStep("connected", wait_connected),
    )


async def test_load_gives_the_extensions_directory() -> None:
    assert await load_values(setup_context("browser")) == (
        CopyValue(Message("browser.setup.load.path"), str(paths.extensions_dir() / "chrome")),
    )


@pytest.fixture
def no_extensions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A daemon installed without its checkout (not editable): no `extensions` next to it."""
    missing = tmp_path / "site-packages" / "extensions"
    monkeypatch.setattr(paths, "extensions_dir", lambda: missing)
    return missing / "chrome"


async def test_load_without_the_directory_names_it(no_extensions: Path) -> None:
    assert await load_values(setup_context("browser")) == missing_extension_dir(no_extensions)


# --- connected -----------------------------------------------------------------------------------


async def test_wait_until_the_extension_connects() -> None:
    hub = FakeHub(connected=False)
    since = hub.health().since
    assert since is not None
    outcome = await wait_connected(setup_context("browser", state=hub))
    assert outcome == WaitOutcome(
        done=False,
        line=Check(
            "check_name.extension",
            False,
            "check.extension_disconnected",
            {"since": since.astimezone(TZ).strftime("%Y-%m-%d %H:%M")},
            name_params={"name": "chrome"},
        ),
    )
    hub.is_connected = True
    assert await wait_connected(setup_context("browser", state=hub)) == WaitOutcome(
        done=True,
        line=Check(
            "check_name.extension",
            True,
            "check.extension_connected",
            {"version": "0.1.0"},
            name_params={"name": "chrome"},
        ),
    )


async def test_a_module_that_does_not_run_gives_its_reason() -> None:
    reason = Message("disabled.no_capability", {"capability": "AppLauncher"})
    outcome = await wait_connected(setup_context("browser", disabled=reason))
    assert outcome == WaitOutcome(
        done=False,
        line=Check.from_message("check_name.module", False, reason, {"id": "browser"}),
    )
    switched_off = await wait_connected(
        setup_context("browser", disabled=Message("disabled.switched_off"))
    )
    assert switched_off.line is not None
    assert switched_off.line.hint_code == "browser.setup.connected.restart"
    assert await wait_connected(setup_context("browser")) == WaitOutcome(done=False)


# --- through the daemon --------------------------------------------------------------------------


@pytest.fixture
def token_file(config_dir: Path) -> Path:
    """The token as `zerknij run` keeps it (the daemon of `open_api` was given the same)."""
    path = config_dir / "api_token"
    path.write_text(TOKEN + "\n", encoding="ascii")
    path.chmod(0o600)
    return path


async def post(api: Api, step: str, body: dict[str, Any]) -> Reply:
    return await api.post(f"{SETUP}/{step}", {"draft": {}, **body})


@pytest.mark.usefixtures("token_file")
async def test_the_token_reaches_only_the_panel_session(open_api: OpenApi) -> None:
    api = await open_api()
    schema = await api.json(SCHEMA_PATH)
    (section,) = [s for s in schema["sections"] if s["id"] == "browser"]
    assert section["setup"] == BROWSER_SETUP.to_json()

    reply = await post(api, "token", {"op": "run"})
    assert reply.status == 200, reply.text
    address = api.daemon.config.api.client_url.replace("http://", "ws://", 1)
    assert reply.json() == {
        "ok": True,
        "lines": [],
        "draft": {},
        "values": [
            {"label": Message(ADDRESS_LABEL).to_json(), "value": address, "secret": False},
            {"label": Message(TOKEN_LABEL).to_json(), "value": TOKEN, "secret": True},
        ],
    }
    # Never logged, by the engine or anything else on the way.
    assert TOKEN not in repr(api.logs)

    # Without the panel's cookie (and its session header) the step does not run.
    panel = api.panel
    headers = {"Origin": panel.origin, "Content-Type": "application/json"}
    for cookie, extra in ((None, api.session), (api.cookie, {})):
        reply = await panel.request(
            "POST",
            f"{SETUP}/token",
            cookie=cookie,
            headers={**headers, **extra},
            body=b'{"op": "run", "draft": {}}',
        )
        assert reply.status == 401
        assert TOKEN not in reply.text
    # Nor with the API token instead of the cookie.
    reply = await panel.request(
        "POST",
        f"{SETUP}/token?token={TOKEN}",
        headers={**headers, "Authorization": f"Bearer {TOKEN}"},
        body=b'{"op": "run", "draft": {}}',
    )
    assert reply.status == 401
    assert reply.text.count(TOKEN) == 0


async def test_the_engine_answers_a_missing_directory_as_a_line(
    open_api: OpenApi, no_extensions: Path
) -> None:
    api = await open_api()
    reply = await post(api, "load", {"op": "values"})
    assert reply.status == 200, reply.text
    (line,) = missing_extension_dir(no_extensions).lines
    assert reply.json() == {"ok": False, "values": [], "lines": [check_to_json(line)]}


async def test_the_running_module_waits_for_the_extension(open_api: OpenApi) -> None:
    api = await open_api()
    hub = api.daemon.extensions["chrome"]
    assert api.daemon.module("browser").setup_state is hub

    reply = await post(api, "connected", {"op": "poll"})
    assert reply.json()["done"] is False

    base = f"http://127.0.0.1:{api.daemon.server.bound_port}"
    async with aiohttp.ClientSession() as http:
        ws, _ = await connect_extension(http, base, "chrome", token=TOKEN)
        await wait_until(lambda: hub.connected)
        reply = await post(api, "connected", {"op": "poll"})
        connected = Check(
            "check_name.extension",
            True,
            "check.extension_connected",
            {"version": "0.1.0"},
            name_params={"name": "chrome"},
        )
        assert reply.json() == {"done": True, "line": check_to_json(connected)}
        await ws.close()
