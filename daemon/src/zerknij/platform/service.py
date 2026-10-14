"""Installing the daemon as a user service started with the graphical session (spec §4.5)."""

from pathlib import Path
from typing import Protocol

from zerknij.core.checks import Check


class ServiceError(Exception):
    """A failed installation step; a human-readable message (it goes to the CLI)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ServiceInstaller(Protocol):
    def install(self, executable: Path) -> list[str]:
        """Installs and (re)starts the service running `executable run`; returns report lines.

        Idempotent. Raises ServiceError.
        """
        ...

    def legacy_installed(self) -> bool:
        """Whether the service from before the rename (deskstation) is still installed."""
        ...

    def legacy_location(self) -> str:
        """Where the service from before the rename is (for messages)."""
        ...

    def retire_legacy(self) -> list[str]:
        """Stops and removes the service from before the rename; returns report lines.

        Its process holds the API port and the USB link. On failure it stays in place and
        ServiceError is raised.
        """
        ...

    async def diagnose(self) -> list[Check]:
        """`doctor` lines about the service's state."""
        ...
