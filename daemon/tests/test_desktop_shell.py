"""`DaemonDesktopShell`: what the daemon gives desktop modules (the tray) to open and quit."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

import pytest
from structlog.testing import capture_logs

from tests.helpers import config as config_helper
from tests.helpers.clock import FakeClock
from tests.helpers.sample_modules import sample_module
from zerknij import quit_marker, ui_launch
from zerknij.actions.settings import NO_LAUNCHER_MESSAGE
from zerknij.config import ApiConfig, Config
from zerknij.contracts.desktop import DesktopError
from zerknij.core.modules import TopicSpec
from zerknij.desktop_shell import DaemonDesktopShell, source_labels
from zerknij.platform.launcher import AppLauncher, LaunchError
from zerknij.settings.access import PANEL_UNAVAILABLE_MESSAGE, LoginCodes
from zerknij.sources.health import HealthData
from zerknij.ui_launch import SETTINGS_START_FILE, UiLaunchError

TOKEN = "t" * 32
LOGIN = "1:133800000000000000"


class FakeLauncher:
    """Records launched commands; the browser is `browser`."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[list[str]] = []
        self.error = error

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        self.calls.append(list(argv))
        if self.error is not None:
            raise self.error

    def browser_command(self) -> list[str] | None:
        return ["browser"]


class Stops:
    def __init__(self) -> None:
        self.count = 0

    def __call__(self) -> None:
        self.count += 1


@pytest.fixture
def state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "state"
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(path))
    return path


def make_shell(
    state_dir: Path,
    *,
    launcher: object | None = None,
    listen: str = "127.0.0.1:8765",
    codes: LoginCodes | None = None,
    stop: Stops | None = None,
    login: str | None = LOGIN,
    labels: Mapping[str, str] | None = None,
) -> DaemonDesktopShell:
    lan = not listen.startswith("127.")
    config: Config = config_helper.make_config(api=ApiConfig(listen=listen, allow_lan=lan))
    return DaemonDesktopShell(
        config=config,
        token=TOKEN,
        launcher=cast(AppLauncher | None, launcher),
        codes=codes or LoginCodes(FakeClock()),
        request_stop=stop or Stops(),
        state_dir=state_dir,
        labels=labels or {},
        current_login=lambda: login,
    )


def _topic(name: str) -> TopicSpec:
    return TopicSpec(name, HealthData)


def test_source_labels_module_names() -> None:
    modules = [
        sample_module("weather", topics=[_topic("weather")]),
        sample_module("media", topics=[_topic("media")]),
        sample_module("empty"),
    ]
    assert source_labels(modules) == {
        "session": "Sesja",
        "clock": "Zegar",
        "weather": "Weather",
        "media": "Media",
    }


def test_source_labels_topic_in_parentheses_for_multi_topic_modules() -> None:
    modules = [sample_module("google", topics=[_topic("calendar"), _topic("chat")])]
    labels = source_labels(modules)
    assert labels["calendar"] == "Google (calendar)"
    assert labels["chat"] == "Google (chat)"


def test_source_labels_core_topics(tmp_path: Path) -> None:
    labels = source_labels([])
    assert labels == {"session": "Sesja", "clock": "Zegar"}
    shell = make_shell(tmp_path, labels=labels)
    assert shell.source_label("session") == "Sesja"
    assert shell.source_label("clock") == "Zegar"


def test_source_label_unknown_topic(tmp_path: Path) -> None:
    shell = make_shell(tmp_path, labels={"weather": "Pogoda"})
    assert shell.source_label("weather") == "Pogoda"
    assert shell.source_label("health") == "health"


async def test_open_display_calls_open_ui(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Config, str, object]] = []

    async def fake_open_ui(config: Config, token: str, *, launcher: AppLauncher) -> Path:
        calls.append((config, token, launcher))
        return state / ui_launch.UI_START_FILE

    monkeypatch.setattr(ui_launch, "open_ui", fake_open_ui)
    launcher = FakeLauncher()
    shell = make_shell(state, launcher=launcher)
    await shell.open_display()
    assert [(token, used) for _config, token, used in calls] == [(TOKEN, launcher)]
    assert calls[0][0].api.port == 8765


async def test_open_display_without_launcher(state: Path) -> None:
    shell = make_shell(state, launcher=None)
    with pytest.raises(DesktopError) as error:
        await shell.open_display()
    assert error.value.message == "Brak AppLauncher na tej platformie"


@pytest.mark.parametrize(
    "failure",
    [UiLaunchError("Brak zbudowanego wyświetlacza"), LaunchError("browser: kod 1")],
    ids=["ui", "launch"],
)
async def test_open_display_error_message(
    state: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    async def failing(config: Config, token: str, *, launcher: AppLauncher) -> Path:
        raise failure

    monkeypatch.setattr(ui_launch, "open_ui", failing)
    shell = make_shell(state, launcher=FakeLauncher())
    with pytest.raises(DesktopError) as error:
        await shell.open_display()
    assert error.value.message == str(failure)
    assert error.value.__cause__ is failure


async def test_open_settings_issues_code_and_opens(state: Path) -> None:
    launcher = FakeLauncher()
    codes = LoginCodes(FakeClock())
    shell = make_shell(state, launcher=launcher, codes=codes)
    await shell.open_settings()
    start = state / SETTINGS_START_FILE
    assert launcher.calls == [["browser", start.as_uri()]]
    page = start.read_text(encoding="utf-8")
    url = page.removeprefix('<script>location.replace("').removesuffix('")</script>\n')
    parts = urlsplit(url)
    assert (parts.netloc, parts.path) == ("127.0.0.1:8765", "/settings/login")
    (code,) = parse_qs(parts.query)["code"]
    assert codes.redeem(code)


@pytest.mark.usefixtures("state")
async def test_open_settings_panel_unavailable(tmp_path: Path) -> None:
    launcher = FakeLauncher()
    shell = make_shell(tmp_path, launcher=launcher, listen="192.168.1.5:8765")
    with pytest.raises(DesktopError) as error:
        await shell.open_settings()
    assert error.value.message == PANEL_UNAVAILABLE_MESSAGE
    assert launcher.calls == []
    without_launcher = make_shell(tmp_path, launcher=None)
    with pytest.raises(DesktopError) as error:
        await without_launcher.open_settings()
    assert error.value.message == NO_LAUNCHER_MESSAGE


def test_quit_writes_marker_and_stops(tmp_path: Path) -> None:
    stop = Stops()
    shell = make_shell(tmp_path, stop=stop)
    with capture_logs() as logs:
        shell.quit_until_next_login()
    assert quit_marker.read(tmp_path) == LOGIN
    assert stop.count == 1
    assert [entry["event"] for entry in logs] == ["quit_requested"]


def test_quit_without_login_stops_without_marker(tmp_path: Path) -> None:
    stop = Stops()
    shell = make_shell(tmp_path, stop=stop, login=None)
    shell.quit_until_next_login()
    assert not quit_marker.exists(tmp_path)
    assert stop.count == 1


def test_quit_marker_write_failure_still_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(state_dir: Path, login: str) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(quit_marker, "write", failing)
    stop = Stops()
    shell = make_shell(tmp_path, stop=stop)
    with capture_logs() as logs:
        shell.quit_until_next_login()
    assert stop.count == 1
    events: list[dict[str, Any]] = logs
    assert [entry["event"] for entry in events] == ["quit_marker_failed", "quit_requested"]
    assert LOGIN not in repr(events)
