"""Neutral base directories (`zerknij.platform.paths`), XDG on Linux."""

from pathlib import Path

import pytest

from zerknij.platform import paths

pytestmark = pytest.mark.linux_only


def test_config_home_and_unit_dir_follow_xdg(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert paths.config_home() == tmp_path / "xdg"
    assert paths.user_unit_dir() == tmp_path / "xdg" / "systemd" / "user"


@pytest.mark.parametrize("value", [None, ""])
def test_config_home_and_unit_dir_default_to_home(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_CONFIG_HOME", value)
    assert paths.config_home() == Path.home() / ".config"
    assert paths.user_unit_dir() == Path.home() / ".config" / "systemd" / "user"


def test_state_home_follows_xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    assert paths.state_home() == tmp_path / "xdg-state"


@pytest.mark.parametrize("value", [None, ""])
def test_state_home_defaults_to_home(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_STATE_HOME", value)
    assert paths.state_home() == Path.home() / ".local" / "state"


def test_linux_daemon_executable_is_bin_zerknij() -> None:
    prefix = Path("/opt/zerknij/.venv")
    assert paths.daemon_executable(prefix) == prefix / "bin" / "zerknij"


def test_linux_uses_journal() -> None:
    assert paths.uses_journal() is True


def test_ccusage_command_linux_unchanged() -> None:
    """The nvm pair the `claude` section had as its default before W14."""
    bin_dir = Path.home() / ".nvm" / "versions" / "node" / "v20.20.2" / "bin"
    assert paths.ccusage_command() == [str(bin_dir / "node"), str(bin_dir / "ccusage")]
