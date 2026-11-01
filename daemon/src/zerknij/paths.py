"""Daemon file paths under the platform base directories, overridable with environment variables
in tests."""

import os
from pathlib import Path

from zerknij.platform import hook_script
from zerknij.platform import paths as platform_paths


def config_dir() -> Path:
    override = os.environ.get("ZERKNIJ_CONFIG_DIR")
    if override:
        return Path(override)
    return platform_paths.config_home() / "zerknij"


def state_dir() -> Path:
    override = os.environ.get("ZERKNIJ_STATE_DIR")
    if override:
        return Path(override)
    return platform_paths.state_home() / "zerknij"


def config_file() -> Path:
    return config_dir() / "config.yaml"


def api_token_file() -> Path:
    return config_dir() / "api_token"


def secrets_file() -> Path:
    return config_dir() / "secrets.yaml"


def state_db_file() -> Path:
    return state_dir() / "state.db"


def google_dir() -> Path:
    return config_dir() / "google"


def google_client_file(account: str) -> Path:
    return google_dir() / f"client-{account}.json"


def google_token_file(account: str) -> Path:
    return google_dir() / f"token-{account}.json"


def claude_dir() -> Path:
    """Claude Code configuration directory: `$CLAUDE_CONFIG_DIR` or `~/.claude`."""
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    if override:
        return Path(override)
    return Path.home() / ".claude"


def claude_settings_file() -> Path:
    return claude_dir() / "settings.json"


def claude_hook_script() -> Path:
    return config_dir() / hook_script.script_name("claude-hook")


def codex_home() -> Path:
    """Codex's data directory: `$CODEX_HOME` or `~/.codex`."""
    override = os.environ.get("CODEX_HOME")
    if override:
        return Path(override)
    return Path.home() / ".codex"


def codex_hook_script() -> Path:
    return config_dir() / hook_script.script_name("codex-hook")


def log_file() -> Path | None:
    """The daemon's log file; `None` where stdout goes to a journal (Linux)."""
    if platform_paths.uses_journal():
        return None
    return state_dir() / "logs" / "zerknij.log"


def extensions_dir() -> Path:
    """`daemon/extensions` of the checkout the package runs from (an editable install, as the
    service runs it): the Chrome extension to load and the Thunderbird add-on to pack."""
    return Path(__file__).resolve().parents[2] / "extensions"
