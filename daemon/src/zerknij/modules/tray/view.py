"""What the tray icon shows for a `health` state (pure)."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

from zerknij.core.store import NOT_YET_READ, RESTORED
from zerknij.platform.tray import TrayState

STARTING_TOOLTIP = "Zerknij: uruchamianie"

# `display_usb.problem` -> its menu line; each one is an error.
_PROBLEM_LINES: Mapping[str, str] = {
    "permission": "Ekran: brak dostępu do portu",
    "version": "Ekran: nieobsługiwana wersja firmware",
}
# `display_usb.state` -> (tooltip phrase, menu line) without a problem.
_STATE_TEXTS: Mapping[str, tuple[str, str]] = {
    "connected": ("ekran podłączony", "Ekran: podłączony"),
    "searching": ("ekran niepodłączony", "Ekran: niepodłączony"),
    "disabled": ("ekran wyłączony", "Ekran: wyłączony"),
}
PROBLEM_PHRASE = "problem z ekranem"


@dataclass(frozen=True)
class TrayIcons:
    ok: Path
    error: Path


def default_icons() -> TrayIcons:
    """The module's own `.ico` files. The package is installed as plain files (editable checkout
    or the Windows bundle's site-packages), so the resource is a real path `LoadImage` can open."""
    icons = files("zerknij.modules.tray") / "icons"
    return TrayIcons(ok=Path(str(icons / "ok.ico")), error=Path(str(icons / "error.ico")))


def errors_phrase(count: int) -> str:
    """The error count with its Polish plural: "1 błąd", "2 błędy", "5 błędów", "22 błędy"."""
    if count == 1:
        word = "błąd"
    elif count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        word = "błędy"
    else:
        word = "błędów"
    return f"{count} {word}"


def _display(display: Mapping[str, Any]) -> tuple[str, str, bool]:
    """(tooltip phrase, menu line, is an error) for `health.display_usb`."""
    problem = display.get("problem")
    if problem is not None:
        return PROBLEM_PHRASE, _PROBLEM_LINES[problem], True
    state = display["state"]
    phrase, line = _STATE_TEXTS[state]
    port = display.get("port")
    if state == "connected" and port:
        line = f"{line} ({port})"
    return phrase, line, False


def _failing(source: Mapping[str, Any]) -> bool:
    """A source that does not work: `error` other than not read yet this run, or `stale` with an
    error other than being restored from the previous run (it failed after having data)."""
    error = source.get("error")
    message = error.get("message") if error is not None else None
    if source["status"] == "error":
        return message != NOT_YET_READ
    if source["status"] == "stale":
        return error is not None and message != RESTORED
    return False


def tray_state(
    health: Mapping[str, Any] | None, *, label: Callable[[str], str], icons: TrayIcons
) -> TrayState:
    """The icon's state for `health` in its JSON form (`HealthData.model_dump(mode="json")`);
    `None` before the daemon has published it."""
    if health is None:
        return TrayState(icon=icons.ok, tooltip=STARTING_TOOLTIP, lines=())
    phrase, display_line, display_error = _display(health["display_usb"])
    lines = [display_line]
    for topic, source in health["sources"].items():
        if _failing(source):
            lines.append(f"{label(topic)}: błąd")
    errors = len(lines) - 1 + (1 if display_error else 0)
    tooltip = f"Zerknij: {phrase}"
    if errors > 0:
        tooltip += f", {errors_phrase(errors)}"
    return TrayState(
        icon=icons.error if errors > 0 else icons.ok, tooltip=tooltip, lines=tuple(lines)
    )
