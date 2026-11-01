"""Guard from `conftest.py`: tests without their own settings do not see the real home directory."""

import os
import pwd
import shutil
import subprocess
from pathlib import Path

import pytest

from zerknij import paths

pytestmark = pytest.mark.linux_only

REMOVED = ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "ZERKNIJ_CONFIG_DIR", "ZERKNIJ_STATE_DIR")


def test_home_is_a_directory_in_tmp_path_not_the_real_one(tmp_path: Path) -> None:
    real_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    assert Path.home() == tmp_path / "home"
    assert Path.home().is_dir()
    assert Path.home() != real_home


def test_default_config_and_state_dirs_live_in_tmp_path(tmp_path: Path) -> None:
    assert paths.config_dir() == tmp_path / "home" / ".config" / "zerknij"
    assert paths.state_dir() == tmp_path / "home" / ".local" / "state" / "zerknij"


def test_claude_dir_is_in_tmp_path_and_overrides_are_unset(tmp_path: Path) -> None:
    assert os.environ["CLAUDE_CONFIG_DIR"] == str(tmp_path / "claude")
    assert [name for name in REMOVED if name in os.environ] == []


def test_codex_home_is_in_tmp_path(tmp_path: Path) -> None:
    assert os.environ["CODEX_HOME"] == str(tmp_path / "codex")
    assert paths.codex_home() == tmp_path / "codex"


def test_codex_on_path_is_the_guard(tmp_path: Path) -> None:
    assert shutil.which("codex") == str(tmp_path / "guard-bin" / "codex")
    result = subprocess.run(["codex", "app-server"], capture_output=True, text=True, check=False)
    assert result.returncode == 97
    assert "zerknij-test-guard" in result.stderr
    assert result.stdout == ""
