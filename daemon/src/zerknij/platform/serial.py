"""Serial ports of the display board: finding the board and an open port (ESP display plan, D3).

`SerialPortHandle` is what the USB link uses of an open port: writes go into a buffer at once,
without `await` (the privacy gate of the USB session relies on this), and the loop sends them.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from zerknij.core.checks import Check

PortErrorKind = Literal["permission", "busy", "gone", "io"]


@dataclass(frozen=True)
class PortCandidate:
    """Board port: `path` to open and `device_key` of a single plug-in of the device.

    `device_key` consists of the USB device path in sysfs, `busnum` and `devnum`. The kernel assigns
    a new `devnum` on every plug-in, so replugging gives a new key.
    """

    path: Path
    device_key: str


class PortError(Exception):
    """Port error with a kind and (optionally) an `errno` code name; message from constants only."""

    def __init__(self, kind: PortErrorKind, detail: str | None = None) -> None:
        self.kind: PortErrorKind = kind
        self.detail = detail
        super().__init__(kind if detail is None else f"{kind} ({detail})")


@dataclass(frozen=True)
class AccessRule:
    """The system rule that lets the user's daemon reach the board's port (on Linux a udev rule):
    whether it is in place, and the command that puts it there (run by the user, with `sudo`)."""

    present: bool
    command: str


class SerialPortHandle(Protocol):
    """Open serial port. Errors are `PortError`; after `aclose`/`close` it is unusable."""

    last_progress: float
    """`time.monotonic()` of the last write progress (or of a write into an empty buffer)."""

    @property
    def pending(self) -> int:
        """Bytes in the daemon's buffer, not yet handed to the kernel."""
        ...

    @property
    def written(self) -> int:
        """Bytes handed to the kernel since the port was opened."""
        ...

    @property
    def end_mark(self) -> int:
        """Position of the buffer end in the stream: `written + pending`."""
        ...

    async def read(self) -> bytes:
        """Waits for data and returns what is available (non-empty); one caller at a time."""
        ...

    def write(self, data: bytes) -> None:
        """Puts bytes into the buffer immediately and synchronously."""
        ...

    async def drain_below(self, limit: int) -> None:
        """Waits until the buffer holds fewer than `limit` bytes."""
        ...

    async def wait_written(self, mark: int) -> None:
        """Waits until the kernel has received bytes up to stream position `mark`."""
        ...

    def set_exclusive(self) -> None:
        """A subsequent open of the port by another program fails with `busy`."""
        ...

    async def aclose(self, timeout: float) -> None:  # noqa: ASYNC109 (limit from contract D4)
        """Closes the port after sending what was already written, at most `timeout` seconds."""
        ...

    def close(self) -> None:
        """Closes the port at once, discarding unsent bytes (idempotent)."""
        ...


class SerialPorts(Protocol):
    def candidates(self) -> list[PortCandidate]:
        """Ports of boards with the display's VID:PID, in port number order."""
        ...

    async def open(self, path: Path) -> SerialPortHandle:
        """Opens a port in raw mode. Raises PortError."""
        ...

    def looks_like_port(self, path: str) -> bool:
        """Whether `path` (from the daemon's response) has the shape of a board port."""
        ...

    async def diagnose(self) -> list[Check]:
        """`doctor` lines about what may disturb the board's port (ModemManager, udev rules)."""
        ...

    def access_rule(self) -> AccessRule | None:
        """The rule for the board's port (blocking: reads files), or None when this platform needs
        none."""
        ...
