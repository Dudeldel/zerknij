"""Windows base directories (`zerknij.platform.windows.paths`): pure, tested on both systems."""

from pathlib import Path

import pytest

from zerknij.platform import paths as neutral
from zerknij.platform.windows import paths


def test_config_home_is_appdata(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    assert paths.config_home() == tmp_path / "roaming"


def test_state_home_is_localappdata(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert paths.state_home() == tmp_path / "local"


@pytest.mark.parametrize("value", [None, ""])
def test_missing_variables_fall_back_to_the_profile(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str | None
) -> None:
    for name in ("APPDATA", "LOCALAPPDATA"):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "profile")
    assert paths.config_home() == tmp_path / "profile" / "AppData" / "Roaming"
    assert paths.state_home() == tmp_path / "profile" / "AppData" / "Local"


def test_daemon_executable_is_pythonw_in_scripts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("sys.platform", "win32")
    prefix = tmp_path / ".venv"
    prefix.mkdir()
    (prefix / "pyvenv.cfg").write_text("", encoding="utf-8")
    assert neutral.daemon_executable(prefix) == prefix / "Scripts" / "pythonw.exe"


@pytest.mark.windows_only
def test_daemon_executable_in_a_venv(tmp_path: Path) -> None:
    """A checkout's venv (it has `pyvenv.cfg`) keeps `pythonw.exe` in `Scripts`."""
    prefix = tmp_path / "daemon" / ".venv"
    prefix.mkdir(parents=True)
    (prefix / "pyvenv.cfg").write_text("", encoding="utf-8")
    assert paths.daemon_executable(prefix) == prefix / "Scripts" / "pythonw.exe"


@pytest.mark.windows_only
def test_daemon_executable_in_a_bundle(tmp_path: Path) -> None:
    """The installed runtime has no venv: `pythonw.exe` is in the prefix itself."""
    prefix = tmp_path / "Zerknij" / "runtime"
    prefix.mkdir(parents=True)
    assert paths.daemon_executable(prefix) == prefix / "pythonw.exe"


def test_windows_has_no_journal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "win32")
    assert neutral.uses_journal() is False


def test_windows_has_no_user_unit_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "win32")
    with pytest.raises(RuntimeError, match="win32"):
        neutral.user_unit_dir()


def test_ccusage_command_windows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`node` from `PATH` and ccusage's entry script from npm's global packages (W14, LC3)."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    cli = tmp_path / "roaming" / "npm" / "node_modules" / "ccusage" / "src" / "cli.js"
    assert paths.ccusage_command() == ["node", str(cli)]
