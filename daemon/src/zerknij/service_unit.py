"""The daemon's executable for the user service (spec §4.5)."""

import sys
from pathlib import Path

from zerknij.platform import paths as platform_paths


def daemon_executable() -> Path:
    return platform_paths.daemon_executable(Path(sys.prefix))
