"""Serial ports of the display board on Windows: pyserial behind the threaded bridge (W8).

Discovery reads pyserial's `comports()` and keeps the board's VID:PID (`serial_logic`). An open
port is a `PyserialPort` (`BlockingPort`) inside a `ThreadedSerialPort`, since the Proactor loop
cannot wait on a COM handle.

Live check results (W8, the plan's "Live check results"):

- LP2: DTR and RTS are both cleared before `open()`. With pyserial's defaults (both asserted)
  every close reset the board: `usbser` drops DTR before RTS, and RTS alone resets the ESP32-S3's
  USB Serial/JTAG. With no line asserted the close has nothing to drop, and the board sends its
  frames without DTR.
- LP3: pyserial keeps the Windows error code only in its exception messages (the `repr` of
  `ctypes.WinError()`), so `winerror_in` reads it from there; errors reach the bridge as `OSError`
  with `winerror` and a constant text, never the localized message.

Timeouts are set on the handle after `open()`: a read returns as soon as any byte has arrived, or
empty after `READ_TIMEOUT_MS` (`ReadIntervalTimeout` and `ReadTotalTimeoutMultiplier` at
`MAXDWORD`), so a frame does not wait for the timeout. A write has no timeout: it ends when the
driver has taken all of it, on an error, or on the cancel when the port closes. A write timeout
would make the stream depend on the partial count the driver reports after it (the bridge sends
the rest), which nobody has measured for `usbser`; a wrong count would break a frame, maybe the
redacted snapshot of a lock. A board that stops reading is caught by the USB session's stall check
(`pending` and `last_progress`), which does not need the write to return. `PyserialPort.write`
makes the overlapped `WriteFile` call itself on pyserial's handle, so that a cancelled write
returns instead of raising pyserial's `SerialTimeoutException`; nothing is resent after a cancel.
"""

import sys

assert sys.platform == "win32"

import asyncio
import ctypes
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import Any

import serial
from serial.tools import list_ports as pyserial_list_ports

from zerknij.core.checks import Check
from zerknij.platform.serial import AccessRule, PortCandidate, SerialPortHandle
from zerknij.platform.windows import serial_logic
from zerknij.platform.windows.serial_bridge import BlockingPort, ThreadedSerialPort
from zerknij.platform.windows.serial_logic import (
    PortInfo,
    board_candidates,
    open_error,
    winerror_in,
)

READ_TIMEOUT_MS = 100

_MAXDWORD = 0xFFFFFFFF
_ERROR_OPERATION_ABORTED = 995
_ERROR_IO_PENDING = 997

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_WriteFile = _kernel32.WriteFile
_WriteFile.argtypes = [
    wintypes.HANDLE,
    ctypes.c_char_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p,
]
_WriteFile.restype = wintypes.BOOL
_GetOverlappedResult = _kernel32.GetOverlappedResult
_GetOverlappedResult.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.BOOL,
]
_GetOverlappedResult.restype = wintypes.BOOL
_SetCommTimeouts = _kernel32.SetCommTimeouts
_SetCommTimeouts.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
_SetCommTimeouts.restype = wintypes.BOOL


class _CommTimeouts(ctypes.Structure):
    _fields_ = [
        ("ReadIntervalTimeout", wintypes.DWORD),
        ("ReadTotalTimeoutMultiplier", wintypes.DWORD),
        ("ReadTotalTimeoutConstant", wintypes.DWORD),
        ("WriteTotalTimeoutMultiplier", wintypes.DWORD),
        ("WriteTotalTimeoutConstant", wintypes.DWORD),
    ]


def port_os_error(winerror: int | None, step: str) -> OSError:
    """`OSError` with `winerror` (when known) and the constant `step` as its text."""
    if winerror is None:
        return OSError(step)
    return OSError(0, step, None, winerror)


def _serial_error(exc: serial.SerialException, step: str) -> OSError:
    return port_os_error(winerror_in(str(exc)), step)


def set_timeouts(handle: int) -> None:
    """Read: return with any data, or empty after `READ_TIMEOUT_MS`; write: no timeout."""
    timeouts = _CommTimeouts(_MAXDWORD, _MAXDWORD, READ_TIMEOUT_MS, 0, 0)
    if not _SetCommTimeouts(handle, ctypes.byref(timeouts)):
        raise port_os_error(ctypes.get_last_error(), "timeouts")


class PyserialPort:
    """`BlockingPort` over an open pyserial `Serial` (Windows); errors are `OSError` with
    `winerror`. `read` and `write` run on different threads (separate overlapped structures)."""

    def __init__(self, port: Any) -> None:
        self._port = port

    def read(self, size: int) -> bytes:
        try:
            data: bytes = self._port.read(size)
        except serial.SerialException as exc:
            raise _serial_error(exc, "read") from None
        return data

    def write(self, data: bytes) -> int:
        """All of `data` once the driver took it; after a cancel (the port is closing) the count
        the driver reported, which nothing relies on."""
        handle = self._port._port_handle
        overlapped = ctypes.byref(self._port._overlapped_write)
        count = wintypes.DWORD()
        # The count comes from `GetOverlappedResult`; an overlapped `WriteFile` gets NULL for it.
        if not _WriteFile(handle, data, len(data), None, overlapped):
            code = ctypes.get_last_error()
            if code != _ERROR_IO_PENDING:
                raise port_os_error(code, "write")
        if not _GetOverlappedResult(handle, overlapped, ctypes.byref(count), True):
            code = ctypes.get_last_error()
            if code != _ERROR_OPERATION_ABORTED:
                raise port_os_error(code, "write")
        return int(count.value)

    def flush(self) -> None:
        try:
            self._port.flush()
        except serial.SerialException as exc:
            raise _serial_error(exc, "flush") from None

    def cancel_read(self) -> None:
        self._port.cancel_read()

    def cancel_write(self) -> None:
        self._port.cancel_write()

    def close(self) -> None:
        try:
            self._port.close()
        except serial.SerialException as exc:
            raise _serial_error(exc, "close") from None


def open_pyserial(name: str) -> BlockingPort:
    """Opens `name` (`COMn`) as LP2 requires: DTR and RTS cleared before `open()`."""
    port = serial.Serial()
    port.port = name
    port.dtr = False
    port.rts = False
    port.timeout = READ_TIMEOUT_MS / 1000
    port.write_timeout = None  # no write timeout (see the module docstring)
    try:
        port.open()
    except serial.SerialException as exc:
        raise _serial_error(exc, "open") from None
    try:
        set_timeouts(port._port_handle)  # type: ignore[attr-defined]  # pyserial internal
    except OSError:
        port.close()
        raise
    return PyserialPort(port)


def _close_abandoned(future: "asyncio.Future[BlockingPort]") -> None:
    """Closes a port whose open finished after the caller was cancelled."""
    if future.cancelled() or future.exception() is not None:
        return
    try:
        future.result().close()
    except OSError:
        pass  # the port is being given up anyway


class WindowsSerialPorts:
    """`SerialPorts` over COM ports: discovery through `comports()`, ports through pyserial."""

    def __init__(
        self,
        *,
        list_ports: Callable[[], list[Any]] = pyserial_list_ports.comports,
        open_port: Callable[[str], BlockingPort] = open_pyserial,
    ) -> None:
        self._list_ports = list_ports
        self._open_port = open_port

    def candidates(self) -> list[PortCandidate]:
        return board_candidates(
            PortInfo(info.device, info.vid, info.pid, info.serial_number, info.location)
            for info in self._list_ports()
        )

    async def open(self, path: Path) -> SerialPortHandle:
        """Opens the port in a worker thread and bridges it to the running loop."""
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(None, self._open_port, str(path))
        try:
            port = await asyncio.shield(future)
        except asyncio.CancelledError:
            future.add_done_callback(_close_abandoned)
            raise
        except OSError as exc:
            winerror = getattr(exc, "winerror", None)
            raise open_error(winerror if isinstance(winerror, int) else None) from None
        try:
            return ThreadedSerialPort(port, loop)
        except BaseException:
            port.close()  # e.g. a thread that failed to start: the port is not left held
            raise

    def looks_like_port(self, path: str) -> bool:
        return serial_logic.looks_like_port(path)

    async def diagnose(self) -> list[Check]:
        """Nothing to check: no ModemManager and no udev rules on Windows."""
        return []

    def access_rule(self) -> AccessRule | None:
        """No rule needed: the user's processes open COM ports as they are (settings plan S24)."""
        return None
