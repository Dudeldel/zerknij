"""Ścieżki plików daemona (XDG), z możliwością nadpisania zmiennymi środowiska w testach."""

import os
from pathlib import Path


def config_dir() -> Path:
    override = os.environ.get("DESKSTATION_CONFIG_DIR")
    if override:
        return Path(override)
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "deskstation"


def state_dir() -> Path:
    override = os.environ.get("DESKSTATION_STATE_DIR")
    if override:
        return Path(override)
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "deskstation"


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
    """Katalog konfiguracji Claude Code: `$CLAUDE_CONFIG_DIR` albo `~/.claude`."""
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    if override:
        return Path(override)
    return Path.home() / ".claude"


def claude_settings_file() -> Path:
    return claude_dir() / "settings.json"


def claude_hook_script() -> Path:
    return config_dir() / "claude-hook.sh"
