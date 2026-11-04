"""Pure logic of the Windows tray icon (`tray_logic`), tested on both systems.

Messages are given by their numeric values from the Windows headers, so the constants are pinned
too.
"""

from zerknij.platform.tray import TrayCommand
from zerknij.platform.windows import tray_logic
from zerknij.platform.windows.tray_logic import (
    MENU_OPEN_DISPLAY,
    MENU_OPEN_SETTINGS,
    MENU_QUIT,
    TOOLTIP_MAX,
    MenuItem,
    command_for,
    cut_tooltip,
    menu_items,
    opens_menu,
)

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

COMMANDS = (
    MenuItem("command", "Otwórz ekran", 1001),
    MenuItem("command", "Otwórz ustawienia", 1002),
    MenuItem("separator"),
    MenuItem("command", "Zakończ", 1003),
)


def test_constants() -> None:
    assert tray_logic.CALLBACK_MESSAGE == 0x8001
    assert tray_logic.STATE_MESSAGE == 0x8002
    assert tray_logic.ICON_ID == 1
    assert TOOLTIP_MAX == 127
    assert (MENU_OPEN_DISPLAY, MENU_OPEN_SETTINGS, MENU_QUIT) == (1001, 1002, 1003)


def test_menu_without_lines() -> None:
    assert menu_items(()) == COMMANDS


def test_menu_with_status_lines_greyed_first() -> None:
    lines = ("Ekran: podłączony (COM5)", "Pogoda: błąd")
    assert menu_items(lines) == (
        MenuItem("status", "Ekran: podłączony (COM5)"),
        MenuItem("status", "Pogoda: błąd"),
        MenuItem("separator"),
        *COMMANDS,
    )


def test_command_for_each_id_and_unknown() -> None:
    assert command_for(MENU_OPEN_DISPLAY) is TrayCommand.OPEN_DISPLAY
    assert command_for(MENU_OPEN_SETTINGS) is TrayCommand.OPEN_SETTINGS
    assert command_for(MENU_QUIT) is TrayCommand.QUIT
    for unknown in (0, 1, 1000, 1004, -1):
        assert command_for(unknown) is None


def test_opens_menu_on_left_and_right_button_up_only() -> None:
    assert opens_menu(WM_LBUTTONUP)
    assert opens_menu(WM_RBUTTONUP)
    for other in (
        0,
        WM_MOUSEMOVE,
        WM_LBUTTONDOWN,
        WM_LBUTTONDBLCLK,
        WM_RBUTTONDOWN,
        WM_CONTEXTMENU,
        0x10000 | WM_LBUTTONUP,
    ):
        assert not opens_menu(other)


def test_tooltip_cut_to_127_with_ellipsis() -> None:
    text = "Zerknij: " + "x" * 200
    cut = cut_tooltip(text)
    assert len(cut) == TOOLTIP_MAX
    assert cut == text[: TOOLTIP_MAX - 1] + "…"


def test_tooltip_short_unchanged() -> None:
    assert cut_tooltip("Zerknij: ekran podłączony, 2 błędy") == (
        "Zerknij: ekran podłączony, 2 błędy"
    )
    exact = "y" * TOOLTIP_MAX
    assert cut_tooltip(exact) == exact
    assert cut_tooltip("") == ""


def utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def test_tooltip_counts_utf16_units_and_keeps_surrogate_pairs() -> None:
    faces = "😀" * 100  # outside the BMP: 2 units each
    cut = cut_tooltip(faces)
    assert cut == "😀" * 63 + "…"
    assert utf16_units(cut) == TOOLTIP_MAX
    # 125 + 2 + 2 units: the first face would leave no room for "…", so it goes whole.
    assert cut_tooltip("x" * 125 + "😀😀") == "x" * 125 + "…"
    fits = "x" * 125 + "😀"  # exactly 127 units
    assert cut_tooltip(fits) == fits
