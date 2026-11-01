"""XDG base directories."""

import sys

assert sys.platform == "linux"

import os
from pathlib import Path

_NVM_NODE_BIN = ".nvm/versions/node/v20.20.2/bin"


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


def ccusage_command() -> list[str]:
    """Node and ccusage from nvm in the home directory (spec §13)."""
    bin_dir = Path.home() / _NVM_NODE_BIN
    return [str(bin_dir / "node"), str(bin_dir / "ccusage")]
