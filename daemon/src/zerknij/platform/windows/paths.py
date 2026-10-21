"""Windows base directories (`%APPDATA%`, `%LOCALAPPDATA%`) and the daemon's executable."""

import os
from pathlib import Path


def config_home() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")


def state_home() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")


def uses_journal() -> bool:
    """Whether stdout goes to a journal: no, the daemon logs to a file."""
    return False


def daemon_executable(prefix: Path) -> Path:
    """`pythonw.exe` of the venv: no console window; the task runs `-m zerknij run`."""
    return prefix / "Scripts" / "pythonw.exe"
