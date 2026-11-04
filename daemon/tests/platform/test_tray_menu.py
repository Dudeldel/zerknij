"""The tray menu model shared by the platform adapters (`platform/tray_menu.py`)."""

from zerknij.platform.tray import TrayCommand
from zerknij.platform.tray_menu import (
    MENU_OPEN_DISPLAY,
    MENU_OPEN_SETTINGS,
    MENU_QUIT,
    MenuItem,
    command_for,
    menu_items,
)

COMMANDS = (
    MenuItem("command", "Otwórz ekran", 1001),
    MenuItem("command", "Otwórz ustawienia", 1002),
    MenuItem("separator"),
    MenuItem("command", "Zakończ", 1003),
)


def test_menu_ids() -> None:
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
