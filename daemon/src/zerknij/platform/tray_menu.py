"""The tray icon's menu, shared by the platform adapters: entries, command ids and labels.

Neutral: the Windows adapter builds its popup menu and the Linux adapter its DBusMenu layout from
the same entries.
"""

from dataclasses import dataclass
from typing import Literal

from zerknij.platform.tray import TrayCommand

MENU_OPEN_DISPLAY = 1001
MENU_OPEN_SETTINGS = 1002
MENU_QUIT = 1003
OPEN_DISPLAY_LABEL = "Otwórz ekran"
OPEN_SETTINGS_LABEL = "Otwórz ustawienia"
QUIT_LABEL = "Zakończ"

_COMMANDS = {
    MENU_OPEN_DISPLAY: TrayCommand.OPEN_DISPLAY,
    MENU_OPEN_SETTINGS: TrayCommand.OPEN_SETTINGS,
    MENU_QUIT: TrayCommand.QUIT,
}


@dataclass(frozen=True)
class MenuItem:
    """One menu entry: a greyed-out status line, a separator or a command with its id."""

    kind: Literal["status", "separator", "command"]
    label: str = ""
    id: int = 0


_SEPARATOR = MenuItem("separator")


def menu_items(lines: tuple[str, ...]) -> tuple[MenuItem, ...]:
    """The menu: each status line, a separator when there are lines, the two open commands, a
    separator, "Zakończ"."""
    status = [MenuItem("status", line) for line in lines]
    if status:
        status.append(_SEPARATOR)
    return (
        *status,
        MenuItem("command", OPEN_DISPLAY_LABEL, MENU_OPEN_DISPLAY),
        MenuItem("command", OPEN_SETTINGS_LABEL, MENU_OPEN_SETTINGS),
        _SEPARATOR,
        MenuItem("command", QUIT_LABEL, MENU_QUIT),
    )


def command_for(menu_id: int) -> TrayCommand | None:
    """The command of a chosen menu id; None for 0 (menu dismissed) and any other id."""
    return _COMMANDS.get(menu_id)
