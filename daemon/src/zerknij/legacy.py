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


class LegacyError(Exception):
    """Błąd migracji czytelny dla człowieka; stary stan zostaje nietknięty."""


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
        old.rename(new)
        report.append(f"Przeniesiono {old} → {new}")
    return report


def migrate_hooks(url: Callable[[], str], *, now: datetime) -> list[str]:
    """Wpisy wskazujące stary skrypt hooka zastępuje wpisami nowego (skrypt z nowym tokenem).

    Najpierw nowe wpisy, potem usunięcie starych: błąd w połowie nie zostawia Claude Code bez
    hooków, a ponowne uruchomienie dokańcza pracę. Przy `ZERKNIJ_CONFIG_DIR` (osobna instancja)
    prawdziwy `settings.json` zostaje nietknięty.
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
            url=url(),
            now=now,
        )
        claude_hooks.uninstall(settings, old_script, now=now)
    except claude_hooks.HooksError as exc:
        return [f"Nie przeniesiono hooków Claude Code: {exc}"]
    return [f"Hooki Claude Code w {settings} wskazują teraz {new_script}"]


def legacy_unit_path() -> Path:
    return service_unit.unit_path().with_name(LEGACY_UNIT)


def retire_legacy_unit() -> list[str]:
    """Zatrzymuje, wyłącza i usuwa stary unit; jego proces trzyma port API i łącze USB.

    Gdy `systemctl` zawiedzie, unit zostaje na miejscu i leci `LegacyError`.
    """
    path = legacy_unit_path()
    if not path.exists():
        return []
    command = ["systemctl", "--user", "disable", "--now", LEGACY_UNIT]
    try:
        result = subprocess.run(command, check=False)
    except OSError as exc:
        raise LegacyError(
            f"Nie można uruchomić `{' '.join(command)}`: {exc.strerror or exc}"
        ) from None
    if result.returncode != 0:
        raise LegacyError(
            f"`{' '.join(command)}` zakończyło się kodem {result.returncode}"
        ) from None
    try:
        path.unlink()
    except OSError as exc:
        raise LegacyError(f"Nie można usunąć {path}: {exc.strerror or exc}") from None
    return [f"Usunięto {path} (usługa zatrzymana i wyłączona)"]
