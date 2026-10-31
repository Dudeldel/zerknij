"""Windows serial ports of the display board: discovery and error codes, pure (tested on every
system).

The adapter (`serial.py`) turns pyserial's `ListPortInfo` into `PortInfo` and its errors into a
Windows error code, so nothing here imports pyserial. Windows has no per-plug-in device key like
Linux's `devnum`, so `device_key` is `COMn|serial|location`: a replug still resets the probe
state, because a scan that misses the device drops its state. A port held by another program
fails to open with "access denied", which is `busy` here, never `permission` (there is no udev
rule to suggest). W8's live check (LP3) confirmed the codes; pyserial keeps them only in its
messages, so `winerror_in` reads them from there.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from zerknij.platform.serial import PortCandidate, PortError, PortErrorKind

USB_VID = 0x303A
USB_PID = 0x1001

ERROR_FILE_NOT_FOUND = 2
ERROR_ACCESS_DENIED = 5
ERROR_BAD_COMMAND = 22
ERROR_GEN_FAILURE = 31
ERROR_OPERATION_ABORTED = 995
ERROR_DEVICE_NOT_CONNECTED = 1167

_ERROR_NAMES = {
    ERROR_FILE_NOT_FOUND: "ERROR_FILE_NOT_FOUND",
    ERROR_ACCESS_DENIED: "ERROR_ACCESS_DENIED",
    ERROR_BAD_COMMAND: "ERROR_BAD_COMMAND",
    ERROR_GEN_FAILURE: "ERROR_GEN_FAILURE",
    ERROR_OPERATION_ABORTED: "ERROR_OPERATION_ABORTED",
    ERROR_DEVICE_NOT_CONNECTED: "ERROR_DEVICE_NOT_CONNECTED",
}
_OPEN_KINDS: dict[int, PortErrorKind] = {
    ERROR_ACCESS_DENIED: "busy",
    ERROR_FILE_NOT_FOUND: "gone",
    ERROR_DEVICE_NOT_CONNECTED: "gone",
}
# Read and write errors after which the device is gone (unplugged, driver gave up).
_GONE_CODES = frozenset(
    {
        ERROR_FILE_NOT_FOUND,
        ERROR_BAD_COMMAND,
        ERROR_GEN_FAILURE,
        ERROR_OPERATION_ABORTED,
        ERROR_DEVICE_NOT_CONNECTED,
    }
)

_COM_NUMBER = re.compile(r"COM(\d+)", re.IGNORECASE)
_PORT_NAME = re.compile(r"COM\d{1,3}", re.IGNORECASE)
# The end of `repr(OSError(errno, text, None, winerror))`, possibly inside pyserial's parentheses.
_WINERROR_AT_END = re.compile(r", None, (\d+)\)\)?$")


@dataclass(frozen=True)
class PortInfo:
    """The fields of pyserial's `ListPortInfo` that discovery uses."""

    device: str
    vid: int | None
    pid: int | None
    serial_number: str | None
    location: str | None


def _port_order(info: PortInfo) -> tuple[int, str]:
    match = _COM_NUMBER.fullmatch(info.device)
    # A name without a COM number (not seen from pyserial on Windows) goes last.
    return (int(match.group(1)) if match else 1 << 30, info.device)


def board_candidates(ports: Iterable[PortInfo]) -> list[PortCandidate]:
    """Ports with the board's VID:PID, by COM number (`COM3` before `COM10`)."""
    boards = sorted(
        (info for info in ports if (info.vid, info.pid) == (USB_VID, USB_PID)), key=_port_order
    )
    return [
        PortCandidate(
            Path(info.device),
            f"{info.device}|{info.serial_number or ''}|{info.location or ''}",
        )
        for info in boards
    ]


def looks_like_port(path: str) -> bool:
    """Whether `path` (from the daemon's response) has the shape of a COM port (`COM1`…`COM999`)."""
    return _PORT_NAME.fullmatch(path) is not None


def _error_name(code: int | None) -> str | None:
    if code is None:
        return None
    return _ERROR_NAMES.get(code, f"winerror {code}")


def winerror_in(message: str) -> int | None:
    """The Windows error code in a pyserial `SerialException` message, `None` without one.

    pyserial formats the `repr` of `ctypes.WinError()` into its messages, e.g. `could not open port
    'COM5': PermissionError(13, '<localized text>', None, 5)`; the code is the last number.
    """
    match = _WINERROR_AT_END.search(message)
    return int(match.group(1)) if match else None


def open_error(winerror: int | None) -> PortError:
    """Error of opening a port: access denied (held by another program) is `busy`, a missing or
    disconnected device `gone`, the rest `io`."""
    kind = _OPEN_KINDS.get(winerror, "io") if winerror is not None else "io"
    return PortError(kind, _error_name(winerror))


def io_error(winerror: int | None) -> PortError:
    """Error of a read or write on an open port: the device is `gone` or it is `io`."""
    return PortError("gone" if winerror in _GONE_CODES else "io", _error_name(winerror))
