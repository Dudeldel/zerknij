"""The desktop shell: what the daemon itself gives desktop modules (the tray icon).

The one service the core provides to modules (`CORE_SERVICES`); only the daemon passes it in
(`build_modules(..., core_services=...)`), so in `doctor` and the settings wizard a module that
asks for it gets nothing.
"""

from typing import Any, Protocol

from zerknij.core.modules import ServiceKey


class DesktopError(Exception):
    """Opening the display or the panel failed; `message` is human-readable (no token, no code)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class DesktopShell(Protocol):
    async def open_display(self) -> None:
        """Opens the web display as `zerknij ui` does; raises `DesktopError`."""
        ...

    async def open_settings(self) -> None:
        """Opens the settings panel logged in, as `zerknij settings` does; raises `DesktopError`."""
        ...

    def quit_until_next_login(self) -> None:
        """Stops the daemon so that it does not start again before the next login."""
        ...

    def source_label(self, topic: str) -> str:
        """The name of the source behind `topic` as people read it (e.g. "Pogoda")."""
        ...


DESKTOP_SHELL: ServiceKey[DesktopShell] = ServiceKey("DesktopShell")

# Service keys the core provides; no module provides them.
CORE_SERVICES: tuple[ServiceKey[Any], ...] = (DESKTOP_SHELL,)
