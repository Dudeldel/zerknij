"""Installing the daemon as a user service started with the graphical session (spec §4.5)."""

from pathlib import Path
from typing import Literal, Protocol

from zerknij.core.checks import Check

# Who restarts the daemon: the service manager (the process is stopped from outside and
# started again) or the process itself (re-executes).
RestartBy = Literal["manager", "self"]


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

    def start(self) -> list[str]:
        """Starts the installed service now (a daemon already running makes it a no-op); returns
        report lines.

        Not installed returns `[]`. Raises ServiceError.
        """
        ...

    def stop(self) -> list[str]:
        """Stops the daemon the service manager runs and keeps the manager from starting it again
        until the next `install`; returns report lines.

        Nothing to do (not installed, not running) returns `[]`. Raises ServiceError.
        """
        ...

    def uninstall(self) -> list[str]:
        """Stops and removes the service; returns report lines (`[]` when not installed).

        Raises ServiceError.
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

    def runs_this_process(self) -> bool:
        """Whether this process is the one the service manager started (False when unknown)."""
        ...

    def restart(self) -> RestartBy:
        """Asks the service manager to restart the daemon, without waiting for it.

        The calling process may be stopped before this returns, so code after
        the call may never run: send any HTTP response first. Raises ServiceError.
        """
        ...

    async def diagnose(self) -> list[Check]:
        """`doctor` lines about the service's state."""
        ...
