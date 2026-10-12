"""Instalacja sprzed zmiany nazwy (deskstation → zerknij, issue #3).

Stare katalogi przechodzą na nowe przez `rename` (te same uprawnienia), tylko gdy nowych
jeszcze nie ma i nie są nadpisane zmienną `ZERKNIJ_*_DIR`. Nic nie jest nadpisywane.
"""

import os
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from zerknij import claude_hooks, paths, service_unit

LEGACY_NAME = "deskstation"
LEGACY_UNIT = f"{LEGACY_NAME}.service"


def legacy_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / LEGACY_NAME


def legacy_state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / LEGACY_NAME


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
        new.parent.mkdir(parents=True, exist_ok=True)
        old.rename(new)
        report.append(f"Przeniesiono {old} → {new}")
    return report


def migrate_hooks(url: Callable[[], str], *, now: datetime) -> list[str]:
    """Wpisy wskazujące stary skrypt hooka zastępuje wpisami nowego (skrypt z nowym tokenem)."""
    settings = paths.claude_settings_file()
    old_script = (legacy_config_dir() / "claude-hook.sh").absolute()
    new_script = paths.claude_hook_script().absolute()
    try:
        document = claude_hooks.load_settings(settings)
        if not claude_hooks.installed_events(document, claude_hooks.hook_command(old_script)):
            return []
        claude_hooks.uninstall(settings, old_script, now=now)
        claude_hooks.install(
            settings,
            new_script,
            token_file=paths.api_token_file().absolute(),
            url=url(),
            now=now,
        )
    except claude_hooks.HooksError as exc:
        return [f"Nie przeniesiono hooków Claude Code: {exc}"]
    return [f"Hooki Claude Code w {settings} wskazują teraz {new_script}"]


def legacy_unit_path() -> Path:
    return service_unit.unit_path().with_name(LEGACY_UNIT)


def retire_legacy_unit() -> list[str]:
    """Zatrzymuje, wyłącza i usuwa stary unit; jego proces trzyma port API i łącze USB."""
    path = legacy_unit_path()
    if not path.exists():
        return []
    subprocess.run(["systemctl", "--user", "disable", "--now", LEGACY_UNIT], check=False)
    path.unlink()
    return [f"Usunięto {path} (usługa zatrzymana i wyłączona)"]
