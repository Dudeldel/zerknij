"""Session lock detection and screen locking (spec §7.1); privacy depends on it."""

from typing import Protocol

from zerknij.core.checks import Check


class SessionLockError(Exception):
    """A failed screen lock; the message is built only from constants (e.g. a DBus error name, not
    its text).
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class SessionLockSink(Protocol):
    """Receiver of what the platform detects (the `session` source)."""

    def set_inputs(self, **changes: bool | None) -> None:
        """Changes automaton inputs (`SessionInputs` fields): `session_locked`,
        `screensaver_active` (`None`: backend unavailable), `sleeping`, `shutting_down` and
        `logged_out`.
        """
        ...

    def report_detection(self, backend: str, ok: bool) -> None:
        """Whether lock detection through `backend` works (`health.session_detection`)."""
        ...


class SessionLock(Protocol):
    async def run(self, sink: SessionLockSink) -> None:
        """Feeds `sink` until cancelled; raises on fatal errors (the source then restarts).

        Fail-closed: losing a backend never clears a lock it reported.
        """
        ...

    async def lock(self) -> None:
        """Locks the screen; raises SessionLockError. The lock itself arrives through `run`."""
        ...

    async def diagnose(self) -> list[Check]:
        """`zerknij doctor` lines about lock detection."""
        ...
