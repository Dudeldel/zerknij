"""`open_ui` (display, task 6): token in a 0600 start file, never in Chrome's argv."""

import json
import os
import re
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest

from tests.helpers import config as config_helper
from zerknij.config import ApiConfig, Config, UiConfig
from zerknij.platform.launcher import LaunchError
from zerknij.platform.linux.launcher import LinuxLauncher
from zerknij.ui_launch import MISSING_UI_MESSAGE, UI_START_FILE, UiLaunchError, open_ui

pytestmark = pytest.mark.linux_only

TOKEN = "k" * 20 + "_-" + "Z" * 20


class FakeLauncher(LinuxLauncher):
    def __init__(self, error: Exception | None = None) -> None:
        super().__init__()
        self.calls: list[list[str]] = []
        self.error = error

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        assert env is None
        assert login_shell is False
        self.calls.append(list(argv))
        if self.error is not None:
            raise self.error


@pytest.fixture
def state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "state"
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(path))
    return path


def make_config(tmp_path: Path, *, with_index: bool = True, **browser: object) -> Config:
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    if with_index:
        (web_dir / "index.html").write_text("<p>ekran</p>", encoding="utf-8")
    return config_helper.make_config(
        ui=UiConfig(dir=web_dir), **({"browser": browser} if browser else {})
    )


async def test_launches_chrome_app_window_without_token_in_argv(
    state: Path, tmp_path: Path
) -> None:
    config = make_config(tmp_path)
    launcher = FakeLauncher()
    start = await open_ui(config, TOKEN, launcher=launcher)
    assert start == state / UI_START_FILE
    assert launcher.calls == [
        ["google-chrome", f"--app=file://{start}", "--window-size=800,480"],
    ]
    assert all(TOKEN not in arg for arg in launcher.calls[0])
    assert all("token" not in arg for arg in launcher.calls[0])


async def test_uses_configured_chrome_command(state: Path, tmp_path: Path) -> None:
    config = make_config(tmp_path, chrome_command=["flatpak", "run", "com.google.Chrome"])
    launcher = FakeLauncher()
    start = await open_ui(config, TOKEN, launcher=launcher)
    assert launcher.calls == [
        ["flatpak", "run", "com.google.Chrome", f"--app=file://{start}", "--window-size=800,480"],
    ]


async def test_switched_off_browser_uses_the_default_chrome_command(
    state: Path, tmp_path: Path
) -> None:
    config = make_config(tmp_path, enabled=False, chrome_command=["flatpak"])
    launcher = FakeLauncher()
    start = await open_ui(config, TOKEN, launcher=launcher)
    assert launcher.calls == [
        ["google-chrome", f"--app=file://{start}", "--window-size=800,480"],
    ]


async def test_start_file_is_private_and_redirects_with_token(state: Path, tmp_path: Path) -> None:
    config = make_config(tmp_path)
    start = await open_ui(config, TOKEN, launcher=FakeLauncher())
    assert stat.S_IMODE(start.stat().st_mode) == 0o600
    text = start.read_text(encoding="utf-8")
    assert text.startswith("<script>") and text.rstrip().endswith("</script>")
    expected = f"http://127.0.0.1:8765/ui/?token={TOKEN}"
    assert f"location.replace({json.dumps(expected)})" in text


async def test_start_file_uses_client_url_of_config(state: Path, tmp_path: Path) -> None:
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "index.html").write_text("x", encoding="utf-8")
    config = Config(api=ApiConfig(listen="127.0.0.1:9321"), ui=UiConfig(dir=web_dir))
    start = await open_ui(config, TOKEN, launcher=FakeLauncher())
    assert f"http://127.0.0.1:9321/ui/?token={TOKEN}" in start.read_text(encoding="utf-8")


async def test_token_with_special_characters_cannot_break_out_of_script(
    state: Path, tmp_path: Path
) -> None:
    nasty = 'a"</script><b>' + "x" * 30
    config = make_config(tmp_path)
    start = await open_ui(config, nasty, launcher=FakeLauncher())
    text = start.read_text(encoding="utf-8")
    assert text.count("</script>") == 1
    assert "<b>" not in text
    arg = text.removeprefix("<script>location.replace(").removesuffix(")</script>\n")
    assert unquote(json.loads(arg).split("token=", 1)[1]) == nasty


async def test_rewrites_start_file_atomically_and_leaves_no_temp_files(
    state: Path, tmp_path: Path
) -> None:
    config = make_config(tmp_path)
    await open_ui(config, TOKEN, launcher=FakeLauncher())
    await open_ui(config, "n" * 40, launcher=FakeLauncher())
    assert sorted(os.listdir(state)) == [UI_START_FILE]
    assert "n" * 40 in (state / UI_START_FILE).read_text(encoding="utf-8")


async def test_missing_index_raises_and_does_not_launch(state: Path, tmp_path: Path) -> None:
    config = make_config(tmp_path, with_index=False)
    launcher = FakeLauncher()
    with pytest.raises(UiLaunchError, match=MISSING_UI_MESSAGE):
        await open_ui(config, TOKEN, launcher=launcher)
    assert launcher.calls == []
    assert not (state / UI_START_FILE).exists()


async def test_unconfigured_dir_raises_and_does_not_launch(state: Path) -> None:
    launcher = FakeLauncher()
    with pytest.raises(UiLaunchError, match=MISSING_UI_MESSAGE):
        await open_ui(Config(), TOKEN, launcher=launcher)
    assert launcher.calls == []


async def test_launch_error_propagates(state: Path, tmp_path: Path) -> None:
    config = make_config(tmp_path)
    with pytest.raises(LaunchError, match="boom"):
        await open_ui(config, TOKEN, launcher=FakeLauncher(LaunchError("boom")))


async def test_start_file_write_error_raises_and_leaves_no_temp_file(
    state: Path, tmp_path: Path
) -> None:
    config = make_config(tmp_path)
    (state / UI_START_FILE).mkdir(parents=True)  # a directory, not the file: `os.replace` fails
    launcher = FakeLauncher()
    with pytest.raises(UiLaunchError, match="Nie można zapisać"):
        await open_ui(config, TOKEN, launcher=launcher)
    assert launcher.calls == []
    assert os.listdir(state) == [UI_START_FILE]


async def test_temp_file_name_has_random_suffix(
    state: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names: list[str] = []
    real_open = os.open

    def spy(path: str | Path, *args: Any, **kwargs: Any) -> int:
        names.append(Path(path).name)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("zerknij.ui_launch.os.open", spy)
    config = make_config(tmp_path)
    for _ in range(2):
        await open_ui(config, TOKEN, launcher=FakeLauncher())
    assert len(set(names)) == 2
    assert all(re.fullmatch(r"\.ui-start\.html\.[0-9a-f]{8}\.tmp", name) for name in names)
