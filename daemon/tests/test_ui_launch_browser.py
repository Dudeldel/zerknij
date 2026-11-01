"""`open_ui` and the browser: `browser.chrome_command`, else the platform launcher's browser.

Not marked `linux_only` (the fake launcher is neutral), so these tests run on both systems;
`test_ui_launch.py` keeps the Linux variants.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from tests.helpers import config as config_helper
from zerknij.config import Config, UiConfig
from zerknij.modules.browser import NO_BROWSER_MESSAGE
from zerknij.ui_launch import UI_START_FILE, UiLaunchError, open_ui

TOKEN = "k" * 20 + "_-" + "Z" * 20


class FakeLauncher:
    """The part of `AppLauncher` that `open_ui` uses."""

    def __init__(self, browser: list[str] | None) -> None:
        self._browser = browser
        self.calls: list[list[str]] = []

    def browser_command(self) -> list[str] | None:
        return self._browser

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        self.calls.append(list(argv))


@pytest.fixture
def state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "state"
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(path))
    return path


def make_config(tmp_path: Path, **browser: object) -> Config:
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "index.html").write_text("<p>ekran</p>", encoding="utf-8")
    return config_helper.make_config(
        ui=UiConfig(dir=web_dir), **({"browser": browser} if browser else {})
    )


async def test_ui_uses_platform_browser(state: Path, tmp_path: Path) -> None:
    launcher = FakeLauncher(["C:\\Chrome\\chrome.exe"])
    start = await open_ui(make_config(tmp_path), TOKEN, launcher=launcher)  # type: ignore[arg-type]
    assert launcher.calls == [
        ["C:\\Chrome\\chrome.exe", f"--app={start.as_uri()}", "--window-size=800,480"]
    ]
    assert start == state / UI_START_FILE


async def test_ui_explicit_command_wins(state: Path, tmp_path: Path) -> None:
    launcher = FakeLauncher(["platform-browser"])
    config = make_config(tmp_path, chrome_command=["flatpak", "run", "com.google.Chrome"])
    start = await open_ui(config, TOKEN, launcher=launcher)  # type: ignore[arg-type]
    assert launcher.calls == [
        ["flatpak", "run", "com.google.Chrome", f"--app={start.as_uri()}", "--window-size=800,480"]
    ]


async def test_ui_without_browser_fails_with_constant(state: Path, tmp_path: Path) -> None:
    launcher = FakeLauncher(None)
    with pytest.raises(UiLaunchError) as info:
        await open_ui(make_config(tmp_path), TOKEN, launcher=launcher)  # type: ignore[arg-type]
    assert str(info.value) == (
        "Nie znaleziono Chrome ani Edge (browser.chrome_command w config.yaml)"
    )
    assert str(info.value) == NO_BROWSER_MESSAGE
    assert TOKEN not in str(info.value)
    assert launcher.calls == []
