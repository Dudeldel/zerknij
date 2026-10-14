"""The daemon's executable for the user service (spec §4.5)."""

import sys
from pathlib import Path


def daemon_executable() -> Path:
    return Path(sys.prefix) / "bin" / "zerknij"
