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
    """`pythonw.exe`: no console window; the task runs `-m zerknij run`. A checkout's venv (it has
    `pyvenv.cfg`) keeps it in `Scripts`; the installed bundle's runtime has no venv and holds it
    in the prefix itself."""
    if (prefix / "pyvenv.cfg").exists():
        return prefix / "Scripts" / "pythonw.exe"
    return prefix / "pythonw.exe"


def ccusage_command() -> list[str]:
    """`node` from `PATH` (Node's installer puts it in the machine `PATH`) and ccusage's entry
    script from npm's global packages (`npm install -g ccusage`), not npm's `.cmd` wrapper
    (W14, LC3)."""
    script = config_home() / "npm" / "node_modules" / "ccusage" / "src" / "cli.js"
    return ["node", str(script)]
