"""Neutral base directories of the user's configuration, state and service units."""

import sys
from pathlib import Path
from types import ModuleType


def _backend() -> ModuleType:
    if sys.platform.startswith("linux"):
        from zerknij.platform.linux import paths

        return paths
    if sys.platform == "win32":
        from zerknij.platform.windows import paths as windows_paths

        return windows_paths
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
    """Directory of the user's service units (systemd; Windows has none)."""
    if not sys.platform.startswith("linux"):
        raise RuntimeError(f"Nieobsługiwana platforma: {sys.platform}")
    result: Path = _backend().user_unit_dir()
    return result


def uses_journal() -> bool:
    """Whether the daemon's stdout goes to the system journal (Linux) rather than a log file."""
    result: bool = _backend().uses_journal()
    return result


def daemon_executable(prefix: Path) -> Path:
    """The daemon's executable for the service, from the venv prefix (`sys.prefix`)."""
    result: Path = _backend().daemon_executable(prefix)
    return result


def ccusage_command() -> list[str]:
    """The default command of ccusage (node and its entry script) where this system's setup puts
    it: nvm on Linux, npm's global packages on Windows (W14, LC3)."""
    result: list[str] = _backend().ccusage_command()
    return result
