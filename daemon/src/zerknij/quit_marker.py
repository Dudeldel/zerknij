"""The quit marker: "Zakończ" in the tray stops the daemon until the next login.

A file in the state directory names the login it was written in (`platform.login`); `zerknij run`
exits at once while it names the current login. Any other content (unreadable, invalid JSON,
no string `login`) counts as no marker.
"""

import json
import os
from pathlib import Path

from zerknij.config_files import sync_dir, write_temp

QUIT_MARKER_FILE = "quit-session.json"
_MODE = 0o600


def path(state_dir: Path) -> Path:
    return state_dir / QUIT_MARKER_FILE


def write(state_dir: Path, login: str) -> None:
    """Writes `{"login": login}` atomically (a temporary file, then a rename); raises `OSError`."""
    state_dir.mkdir(parents=True, exist_ok=True)
    data = json.dumps({"login": login}).encode()
    temp = write_temp(state_dir, QUIT_MARKER_FILE, data, _MODE)
    try:
        os.replace(temp, path(state_dir))
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    sync_dir(state_dir)


def read(state_dir: Path) -> str | None:
    """The login the marker names; `None` when it is missing, unreadable or malformed."""
    try:
        content = json.loads(path(state_dir).read_bytes())
    except (OSError, ValueError):
        return None
    login = content.get("login") if isinstance(content, dict) else None
    return login if isinstance(login, str) else None


def exists(state_dir: Path) -> bool:
    """Whether a marker file is there (valid or not)."""
    return os.path.lexists(path(state_dir))


def remove(state_dir: Path) -> None:
    """Removes the marker; a missing one is fine, any other `OSError` propagates."""
    path(state_dir).unlink(missing_ok=True)
