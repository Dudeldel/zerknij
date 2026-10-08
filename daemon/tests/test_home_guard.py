"""Strażnik z `conftest.py`: testy bez własnych ustawień nie widzą prawdziwego katalogu domowego."""

import os
import pwd
from pathlib import Path

from deskstation import paths

REMOVED = ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "DESKSTATION_CONFIG_DIR", "DESKSTATION_STATE_DIR")


def test_home_is_a_directory_in_tmp_path_not_the_real_one(tmp_path: Path) -> None:
    real_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    assert Path.home() == tmp_path / "home"
    assert Path.home().is_dir()
    assert Path.home() != real_home


def test_default_config_and_state_dirs_live_in_tmp_path(tmp_path: Path) -> None:
    assert paths.config_dir() == tmp_path / "home" / ".config" / "deskstation"
    assert paths.state_dir() == tmp_path / "home" / ".local" / "state" / "deskstation"


def test_claude_dir_is_in_tmp_path_and_overrides_are_unset(tmp_path: Path) -> None:
    assert os.environ["CLAUDE_CONFIG_DIR"] == str(tmp_path / "claude")
    assert [name for name in REMOVED if name in os.environ] == []
