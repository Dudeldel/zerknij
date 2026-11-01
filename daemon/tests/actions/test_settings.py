"""Action `settings.open`: the settings panel in the browser, with a login code of the daemon."""

from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.helpers import config as config_helper
from tests.helpers.clock import FakeClock
from tests.test_ui_launch import FakeLauncher
from zerknij.actions.settings import NO_LAUNCHER_MESSAGE, register_settings_actions
from zerknij.config import ApiConfig
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.platform.launcher import LaunchError
from zerknij.settings.access import PANEL_UNAVAILABLE_MESSAGE, LoginCodes
from zerknij.ui_launch import SETTINGS_START_FILE

pytestmark = pytest.mark.linux_only  # the Linux launcher of tests/test_ui_launch.py


@pytest.fixture
def state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "state"
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(path))
    return path


def registry_with(
    listen: str = "127.0.0.1:8765", launcher: FakeLauncher | None = None
) -> tuple[ActionRegistry, LoginCodes]:
    registry = ActionRegistry()
    codes = LoginCodes(FakeClock())
    lan = not listen.startswith("127.")
    config = config_helper.make_config(api=ApiConfig(listen=listen, allow_lan=lan))
    register_settings_actions(registry, config=config, codes=codes, launcher=launcher)
    return registry, codes


async def test_opens_the_panel_with_a_code_the_daemon_accepts(state: Path) -> None:
    launcher = FakeLauncher()
    registry, codes = registry_with(launcher=launcher)
    assert await registry.invoke("settings.open", {}, active=True) == {}
    start = state / SETTINGS_START_FILE
    assert launcher.calls == [["google-chrome", start.as_uri()]]
    page = start.read_text(encoding="utf-8")
    url = page.removeprefix('<script>location.replace("').removesuffix('")</script>\n')
    parts = urlsplit(url)
    assert (parts.netloc, parts.path) == ("127.0.0.1:8765", "/settings/login")
    (code,) = parse_qs(parts.query)["code"]
    assert codes.redeem(code)


@pytest.mark.usefixtures("state")
async def test_unavailable_without_a_local_listen_address() -> None:
    launcher = FakeLauncher()
    registry, _ = registry_with("192.168.1.5:8765", launcher)
    with pytest.raises(ActionError) as error:
        await registry.invoke("settings.open", {}, active=True)
    assert (error.value.code, error.value.message) == ("unavailable", PANEL_UNAVAILABLE_MESSAGE)
    assert launcher.calls == []


@pytest.mark.usefixtures("state")
async def test_unavailable_without_a_launcher() -> None:
    registry, _ = registry_with(launcher=None)
    with pytest.raises(ActionError) as error:
        await registry.invoke("settings.open", {}, active=True)
    assert (error.value.code, error.value.message) == ("unavailable", NO_LAUNCHER_MESSAGE)


@pytest.mark.usefixtures("state")
async def test_a_failed_launch_is_failed() -> None:
    registry, _ = registry_with(launcher=FakeLauncher(LaunchError("google-chrome: kod 1")))
    with pytest.raises(ActionError) as error:
        await registry.invoke("settings.open", {}, active=True)
    assert (error.value.code, error.value.message) == ("failed", "google-chrome: kod 1")
