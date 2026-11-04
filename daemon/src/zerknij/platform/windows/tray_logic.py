"""Pure logic of the Windows tray icon: menu items and ids, clicks, the tooltip cut.

The adapter (`tray.py`) builds the menu and reads the notify callback with these; this module
imports nothing Windows-only. Message values come from the Windows headers (winuser.h).
"""

from dataclasses import dataclass
from typing import Literal

from zerknij.platform.tray import TrayCommand

# `WM_APP + 1`: the icon's callback (`uCallbackMessage`); `WM_APP + 2`: a new state to show.
CALLBACK_MESSAGE = 0x8001
STATE_MESSAGE = 0x8002
ICON_ID = 1
# `NOTIFYICONDATAW.szTip` holds 128 UTF-16 units with the terminating null.
TOOLTIP_MAX = 127
_ELLIPSIS = "…"

MENU_OPEN_DISPLAY = 1001
MENU_OPEN_SETTINGS = 1002
MENU_QUIT = 1003
OPEN_DISPLAY_LABEL = "Otwórz ekran"
OPEN_SETTINGS_LABEL = "Otwórz ustawienia"
QUIT_LABEL = "Zakończ"

# The classic notify protocol (no `NIM_SETVERSION`): `lParam` of the callback is the mouse message.
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205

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


def opens_menu(lparam: int) -> bool:
    """Whether the icon's callback opens the menu: a left or right button released on it."""
    return lparam in (WM_LBUTTONUP, WM_RBUTTONUP)


def cut_tooltip(text: str) -> str:
    """`text` cut to `TOOLTIP_MAX` characters; a cut text ends with "…"."""
    if len(text) <= TOOLTIP_MAX:
        return text
    return text[: TOOLTIP_MAX - len(_ELLIPSIS)] + _ELLIPSIS
