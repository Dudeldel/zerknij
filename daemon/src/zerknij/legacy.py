"""Installation from before the rename (deskstation → zerknij, issue #3).

Old directories become new ones through `rename` (same permissions), only when the new ones do not
exist yet and are not overridden by a `ZERKNIJ_*_DIR` variable. Nothing is overwritten.
"""

import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from zerknij import paths
from zerknij.modules.claude import hooks as claude_hooks
from zerknij.platform import paths as platform_paths

LEGACY_NAME = "deskstation"


def legacy_config_dir() -> Path:
    return platform_paths.config_home() / LEGACY_NAME


def legacy_state_dir() -> Path:
    return platform_paths.state_home() / LEGACY_NAME


def migrate_dirs() -> list[str]:
    report: list[str] = []
    pairs = (
        ("ZERKNIJ_CONFIG_DIR", legacy_config_dir(), paths.config_dir()),
        ("ZERKNIJ_STATE_DIR", legacy_state_dir(), paths.state_dir()),
    )
    for override, old, new in pairs:
        if os.environ.get(override) or not old.is_dir():
            continue
        if new.exists():
            report.append(f"Pominięto {old}: {new} już istnieje")
            continue
        old.rename(new)
        report.append(f"Przeniesiono {old} → {new}")
    return report


def migrate_hooks(client_url: Callable[[], str], *, now: datetime) -> list[str]:
    """Entries pointing to the old hook script are replaced with entries of the new one (script with
    a new token, posting to the hook address under `client_url()`).

    New entries first, then removal of the old ones: an error halfway does not leave Claude Code
    without hooks, and rerunning finishes the job. With `ZERKNIJ_CONFIG_DIR` (a separate instance)
    the real `settings.json` stays untouched.
    """
    if os.environ.get("ZERKNIJ_CONFIG_DIR"):
        return []
    settings = paths.claude_settings_file()
    old_script = (legacy_config_dir() / "claude-hook.sh").absolute()
    new_script = paths.claude_hook_script().absolute()
    try:
        document = claude_hooks.load_settings(settings)
        if not claude_hooks.installed_events(document, claude_hooks.hook_command(old_script)):
            return []
        claude_hooks.install(
            settings,
            new_script,
            token_file=paths.api_token_file().absolute(),
            url=claude_hooks.hook_url(client_url()),
            now=now,
        )
        claude_hooks.uninstall(settings, old_script, now=now)
    except claude_hooks.HooksError as exc:
        return [f"Nie przeniesiono hooków Claude Code: {exc}"]
    return [f"Hooki Claude Code w {settings} wskazują teraz {new_script}"]
