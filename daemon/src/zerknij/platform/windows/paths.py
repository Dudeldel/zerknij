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


def ccusage_command() -> list[str]:
    """`node` from `PATH` (Node's installer puts it in the machine `PATH`) and ccusage's entry
    script from npm's global packages (`npm install -g ccusage`), not npm's `.cmd` wrapper
    (W14, LC3)."""
    script = config_home() / "npm" / "node_modules" / "ccusage" / "src" / "cli.js"
    return ["node", str(script)]
