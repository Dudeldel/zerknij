"""Pure logic of the Windows tray icon: messages, clicks, the tooltip cut.

The adapter (`tray.py`) reads the notify callback with these and builds the menu from the shared
model (`platform/tray_menu.py`); this module imports nothing Windows-only. Message values come
from the Windows headers (winuser.h).
"""

# `WM_APP + 1`: the icon's callback (`uCallbackMessage`); `WM_APP + 2`: a new state to show.
CALLBACK_MESSAGE = 0x8001
STATE_MESSAGE = 0x8002
ICON_ID = 1
# `NOTIFYICONDATAW.szTip` holds 128 UTF-16 code units with the terminating null.
TOOLTIP_MAX = 127
_ELLIPSIS = "…"

# The classic notify protocol (no `NIM_SETVERSION`): `lParam` of the callback is the mouse message.
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205


def opens_menu(lparam: int) -> bool:
    """Whether the icon's callback opens the menu: a left or right button released on it."""
    return lparam in (WM_LBUTTONUP, WM_RBUTTONUP)


def _units(char: str) -> int:
    """UTF-16 code units of one character: 2 outside the Basic Multilingual Plane."""
    return 2 if ord(char) > 0xFFFF else 1


def cut_tooltip(text: str) -> str:
    """`text` cut to `TOOLTIP_MAX` UTF-16 code units (the shell's measure); a cut text ends with
    "…" and never splits a surrogate pair."""
    if len(text.encode("utf-16-le")) // 2 <= TOOLTIP_MAX:
        return text
    budget = TOOLTIP_MAX - _units(_ELLIPSIS)
    kept: list[str] = []
    for char in text:
        budget -= _units(char)
        if budget < 0:
            break
        kept.append(char)
    return "".join(kept) + _ELLIPSIS
