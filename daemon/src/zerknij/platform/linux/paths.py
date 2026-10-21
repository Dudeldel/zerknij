"""XDG base directories."""

import sys

assert sys.platform == "linux"

import os
from pathlib import Path


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def state_home() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")


def user_unit_dir() -> Path:
    return config_home() / "systemd" / "user"


def uses_journal() -> bool:
    """Whether stdout goes to a journal: yes, under systemd."""
    return True


def daemon_executable(prefix: Path) -> Path:
    return prefix / "bin" / "zerknij"
