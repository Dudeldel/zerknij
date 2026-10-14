"""Neutral base directories of the user's configuration, state and service units."""

import sys
from pathlib import Path
from types import ModuleType


def _backend() -> ModuleType:
    if sys.platform.startswith("linux"):
        from zerknij.platform.linux import paths

        return paths
    raise RuntimeError(f"Nieobsługiwana platforma: {sys.platform}")


def config_home() -> Path:
    """Base directory of per-user configuration (the daemon's own lives in a subdirectory)."""
    result: Path = _backend().config_home()
    return result


def state_home() -> Path:
    """Base directory of per-user persistent state."""
    result: Path = _backend().state_home()
    return result


def user_unit_dir() -> Path:
    """Directory of the user's service units."""
    result: Path = _backend().user_unit_dir()
    return result
