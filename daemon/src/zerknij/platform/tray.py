"""The tray icon: a status icon with a tooltip and a menu in the system's notification area."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol


class TrayCommand(StrEnum):
    """A command chosen in the icon's menu."""

    OPEN_DISPLAY = "open_display"
    OPEN_SETTINGS = "open_settings"
    QUIT = "quit"


@dataclass(frozen=True)
class TrayState:
    """What the icon shows: the icon file, the tooltip and the greyed-out status lines of the
    menu, in order."""

    icon: Path
    tooltip: str
    lines: tuple[str, ...]


class TrayError(Exception):
    """The icon's thread failed; the message is built only from constants and an exception class
    name."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class TrayIcon(Protocol):
    async def run(self, on_command: Callable[[TrayCommand], None]) -> None:
        """Adds the icon with the last state passed to `show` and keeps it until cancelled;
        removes it on the way out.

        `on_command` is called on the event loop. Raises `TrayError` when the window thread
        fails.
        """
        ...

    def show(self, state: TrayState) -> None:
        """Shows `state`; callable from the event loop at any time, before or during `run`. Only
        the latest state counts."""
        ...

    async def host_problem(self) -> str | None:
        """None when the icon has somewhere to go (a notification area); otherwise a reason in
        Polish for `doctor`."""
        ...
