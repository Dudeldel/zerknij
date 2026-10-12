"""Serial port of the display board: raw termios mode and I/O through the asyncio loop, no threads.

DTR and RTS are never changed here: the kernel (cdc_acm) raises both with one request on open
and drops both on close (`HUPCL`), which is why the ESP32-S3 (USB-Serial-JTAG) does not reset.
Setting the lines one by one (`TIOCMBIS`, `TIOCMBIC`, `TIOCMSET`) could trigger the reset
sequence, so those calls are absent.

`write` puts bytes into the buffer immediately, without `await`; the loop's writer sends them.
The privacy gate of the USB session relies on this: a frame lands in the buffer under the same
lock under which it was built.

Reading and writing go through `loop.add_reader` and `add_writer`, without threads. Only the
calls that send synchronous USB control messages on cdc_acm, and may wait up to 5 s with a
hung board, run in a thread (`asyncio.to_thread`): the open with `tcsetattr`
(SET_LINE_CODING) and the final `os.close` in `aclose` (HUPCL: SET_CONTROL_LINE_STATE).
"""

from __future__ import annotations

import asyncio
import errno
import fcntl
import os
import struct
import termios
import time
import tty
from collections import deque
from pathlib import Path
from typing import Literal

PortErrorKind = Literal["permission", "busy", "gone", "io"]

_OPEN_FLAGS = os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_CLOEXEC
_READ_CHUNK = 64 * 1024
_OPEN_KINDS: dict[int, PortErrorKind] = {
    errno.EACCES: "permission",
    errno.EPERM: "permission",
    errno.EBUSY: "busy",
    errno.ENOENT: "gone",
    errno.ENODEV: "gone",
    errno.ENXIO: "gone",
}
# Read and write errors after which the device is gone (unplugged, disconnected).
_GONE_ERRNOS = frozenset({errno.EIO, errno.ENODEV, errno.ENXIO, errno.ENOENT})


class PortError(Exception):
    """Port error with a kind and (optionally) an `errno` code name; message from constants only."""

    def __init__(self, kind: PortErrorKind, detail: str | None = None) -> None:
        self.kind: PortErrorKind = kind
        self.detail = detail
        super().__init__(kind if detail is None else f"{kind} ({detail})")


def _errno_name(code: int | None) -> str | None:
    if code is None:
        return None
    return errno.errorcode.get(code, f"errno {code}")


def _open_error(code: int | None) -> PortError:
    kind = _OPEN_KINDS.get(code, "io") if code is not None else "io"
    return PortError(kind, _errno_name(code))


def _io_error(code: int | None) -> PortError:
    return PortError("gone" if code in _GONE_ERRNOS else "io", _errno_name(code))


def _termios_errno(exc: termios.error) -> int | None:
    code = exc.args[0] if exc.args else None
    return code if isinstance(code, int) else None


def _open_raw(path: Path) -> int:
    """Opens the port and sets raw mode (blocking: called in a thread)."""
    try:
        fd = os.open(path, _OPEN_FLAGS)
    except OSError as exc:
        raise _open_error(exc.errno) from None
    try:
        attrs = termios.tcgetattr(fd)
        tty.cfmakeraw(attrs)
        attrs[tty.CFLAG] |= termios.CLOCAL | termios.HUPCL | termios.CREAD
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except termios.error as exc:
        os.close(fd)
        raise _open_error(_termios_errno(exc)) from None
    except OSError as exc:
        os.close(fd)
        raise _open_error(exc.errno) from None
    return fd


def _close_quietly(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass


class SerialPort:
    """Open serial port. Created by `SerialPort.open`, closed by `aclose`/`close`."""

    _KERNEL_QUEUE_POLL_S = 0.01

    def __init__(self, fd: int, loop: asyncio.AbstractEventLoop) -> None:
        self._fd = fd
        self._loop = loop
        self._closed = False
        self._closing = False
        self._error: PortError | None = None
        self._exclusive = False
        self._out: deque[bytes] = deque()
        self._out_offset = 0
        self._pending = 0
        self._writer_registered = False
        self._reading = False
        self._read_waiter: asyncio.Future[None] | None = None
        self._drain_waiters: list[tuple[int, asyncio.Future[None]]] = []
        self._written = 0
        self._written_waiters: list[tuple[int, asyncio.Future[None]]] = []
        self.last_progress = time.monotonic()

    @classmethod
    async def open(cls, path: Path) -> SerialPort:
        """Opens the port in raw mode with `CLOCAL` and `HUPCL`; the kernel sets DTR and RTS.

        `os.open` and termios run in a thread (USB control messages). Errors: `permission`
        (EACCES, EPERM), `busy` (EBUSY, e.g. port in exclusive mode), `gone` (no file or device),
        `io` (the rest, including a file that is not a terminal). Cancelling during the open closes
        the descriptor once the thread finishes.
        """
        loop = asyncio.get_running_loop()
        opening = asyncio.ensure_future(asyncio.to_thread(_open_raw, path))
        try:
            fd = await asyncio.shield(opening)
        except asyncio.CancelledError:
            opening.add_done_callback(_close_opened_fd)
            raise
        return cls(fd, loop)

    @property
    def pending(self) -> int:
        """Bytes in the daemon's buffer, not yet handed to the kernel."""
        return self._pending

    @property
    def written(self) -> int:
        """Bytes handed to the kernel since the port was opened."""
        return self._written

    @property
    def end_mark(self) -> int:
        """Position of the buffer end in the stream: `written + pending`.

        Read right after `write`, it points to the end of the written bytes;
        `wait_written(end_mark)` waits until all of them reach the kernel.
        """
        return self._written + self._pending

    # --- reading ---

    async def read(self) -> bytes:
        """Waits for data and returns what is available (non-empty result).

        EOF or EIO (unplugged board) gives `PortError("gone")`. One caller reads at a time.
        The loop's reader only wakes `read`; `read` itself reads the bytes after waking up, so
        cancellation never loses them.
        """
        self._check_usable()
        if self._reading:
            raise RuntimeError("SerialPort.read już czeka")
        self._reading = True
        try:
            while True:
                self._check_usable()
                data = self._try_read()
                if data is not None:
                    return data
                waiter: asyncio.Future[None] = self._loop.create_future()
                self._read_waiter = waiter
                self._loop.add_reader(self._fd, self._on_readable)
                try:
                    await waiter
                finally:
                    self._read_waiter = None
                    if not self._closed:
                        self._loop.remove_reader(self._fd)
        finally:
            self._reading = False

    def _try_read(self) -> bytes | None:
        """Bytes from the descriptor, or `None` when nothing is waiting; errors as `PortError`."""
        try:
            data = os.read(self._fd, _READ_CHUNK)
        except BlockingIOError:
            return None
        except OSError as exc:
            error = _io_error(exc.errno)
            self._fail(error)
            raise error from None
        if not data:
            error = PortError("gone", "EOF")
            self._fail(error)
            raise error
        return data

    def _on_readable(self) -> None:
        self._loop.remove_reader(self._fd)
        waiter = self._read_waiter
        if waiter is not None and not waiter.done():
            waiter.set_result(None)

    # --- writing ---

    def write(self, data: bytes) -> None:
        """Puts bytes into the buffer immediately and synchronously; the loop's writer sends them.

        A closed port, one being closed (`aclose`) or one after an error gives `PortError`. An empty
        buffer refilled by a write sets `last_progress` to now, so that the time without progress is
        counted from that moment.
        """
        self._check_usable()
        if self._closing:
            raise PortError("io", "closed")
        if not data:
            return
        if self._pending == 0:
            self.last_progress = time.monotonic()
        self._out.append(bytes(data))
        self._pending += len(data)
        if not self._writer_registered:
            self._loop.add_writer(self._fd, self._on_writable)
            self._writer_registered = True

    def _on_writable(self) -> None:
        if self._closed or self._error is not None:
            return
        progressed = False
        while self._out:
            chunk = self._out[0]
            view = memoryview(chunk)[self._out_offset :]
            try:
                # Chunks in the buffer are non-empty, so `os.write` on a non-blocking
                # descriptor returns a number > 0 or raises `BlockingIOError`; a result of 0
                # does not occur, and neither does a writer loop without progress.
                written = os.write(self._fd, view)
            except BlockingIOError:
                break
            except OSError as exc:
                self._fail(_io_error(exc.errno))
                return
            progressed = True
            self._pending -= written
            self._written += written
            if written < len(view):
                self._out_offset += written
                break
            self._out.popleft()
            self._out_offset = 0
        if not self._out:
            self._remove_writer()
        if progressed or not self._out:
            self.last_progress = time.monotonic()
        self._wake_drain_waiters()

    async def drain_below(self, limit: int) -> None:
        """Waits until the buffer holds fewer than `limit` bytes (`drain_below(1)`: empty buffer).

        A port error or closing interrupts the wait with `PortError`.
        """
        if limit < 1:
            raise ValueError("limit musi być dodatni")
        self._check_usable()
        if self._pending < limit:
            return
        waiter: asyncio.Future[None] = self._loop.create_future()
        entry = (limit, waiter)
        self._drain_waiters.append(entry)
        try:
            await waiter
        finally:
            if entry in self._drain_waiters:
                self._drain_waiters.remove(entry)

    async def wait_written(self, mark: int) -> None:
        """Waits until the kernel has received bytes up to stream position `mark` (`end_mark`).

        A port error or closing interrupts the wait with `PortError`.
        """
        self._check_usable()
        if self._written >= mark:
            return
        waiter: asyncio.Future[None] = self._loop.create_future()
        entry = (mark, waiter)
        self._written_waiters.append(entry)
        try:
            await waiter
        finally:
            if entry in self._written_waiters:
                self._written_waiters.remove(entry)

    def _wake_drain_waiters(self) -> None:
        for limit, waiter in self._drain_waiters:
            if self._pending < limit and not waiter.done():
                waiter.set_result(None)
        for mark, waiter in self._written_waiters:
            if self._written >= mark and not waiter.done():
                waiter.set_result(None)

    # --- exclusive mode and closing ---

    def set_exclusive(self) -> None:
        """`TIOCEXCL`: a subsequent open of the port by another program gives `EBUSY`."""
        self._check_usable()
        try:
            fcntl.ioctl(self._fd, termios.TIOCEXCL)
        except OSError as exc:
            raise _io_error(exc.errno) from None
        self._exclusive = True

    async def aclose(self, timeout: float) -> None:  # noqa: ASYNC109 (limit from contract D4)
        """Closes the port after sending what was already written, at most `timeout` seconds.

        In order: `drain_below(1)` (daemon buffer to kernel), then polling about every 10 ms until
        the kernel's output queue (`TIOCOUTQ`, in-flight URBs on cdc_acm) is empty. A queue that
        is still stuck after the limit (the board is not receiving) is discarded (`TCOFLUSH`), so
        that the close in the kernel does not wait up to `closing_wait` (30 s for cdc_acm). The
        final `os.close` runs in a thread. From the start of `aclose`, `write` gives `PortError`.
        A port error interrupts the wait and closes the port at once. Idempotent.
        """
        if self._closed or self._closing:
            return
        self._closing = True
        try:
            async with asyncio.timeout(timeout):
                await self.drain_below(1)
                # The kernel gives no queue-drained event, hence the polling.
                while self._kernel_out_queue() > 0:  # noqa: ASYNC110
                    await asyncio.sleep(self._KERNEL_QUEUE_POLL_S)
        except (TimeoutError, PortError):
            pass
        if self._closed:
            return
        fd = self._shutdown()
        await asyncio.to_thread(_close_quietly, fd)

    def close(self) -> None:
        """Closes the port at once (idempotent): the error and disconnect path.

        Removes the reader and writer, discards the daemon buffer and the unsent kernel queue.
        Callers waiting in `read` and `drain_below` get `PortError("io", "closed")`.

        Risk: `os.close` is synchronous here. On cdc_acm with `HUPCL` the kernel sends a USB
        control message on it (dropping DTR and RTS), which with a hung but still plugged-in board
        can block the loop for up to 5 s. With the device unplugged it returns at once.
        The regular close is `aclose`.
        """
        if self._closed:
            return
        self._closing = True
        _close_quietly(self._shutdown())

    def _shutdown(self) -> int:
        """Everything from closing except the `os.close` itself; returns the descriptor to close."""
        self._closed = True
        self._loop.remove_reader(self._fd)
        self._remove_writer()
        if self._exclusive:
            try:
                fcntl.ioctl(self._fd, termios.TIOCNXCL)
            except OSError:
                pass
        if self._kernel_out_queue() > 0:
            try:
                termios.tcflush(self._fd, termios.TCOFLUSH)
            except (termios.error, OSError):
                pass
        self._out.clear()
        self._out_offset = 0
        self._pending = 0
        self._reject_waiters(PortError("io", "closed"))
        return self._fd

    def _kernel_out_queue(self) -> int:
        """Bytes in the kernel's output queue (`TIOCOUTQ`).

        A pseudo-terminal always reports 0 (bytes land straight in the other side's input buffer),
        so in tests on pseudo-terminals nothing is discarded on close.
        """
        try:
            raw = fcntl.ioctl(self._fd, termios.TIOCOUTQ, struct.pack("i", 0))
        except OSError:
            return 0
        return int(struct.unpack("i", raw)[0])

    # --- state ---

    def _check_usable(self) -> None:
        if self._closed:
            raise PortError("io", "closed")
        if self._error is not None:
            raise PortError(self._error.kind, self._error.detail)

    def _remove_writer(self) -> None:
        if self._writer_registered:
            self._loop.remove_writer(self._fd)
            self._writer_registered = False

    def _fail(self, error: PortError) -> None:
        """First I/O error: the port is unusable until closed, waiting callers get the error."""
        if self._error is not None or self._closed:
            return
        self._error = error
        self._loop.remove_reader(self._fd)
        self._remove_writer()
        self._reject_waiters(error)

    def _reject_waiters(self, error: PortError) -> None:
        waiter = self._read_waiter
        if waiter is not None and not waiter.done():
            waiter.set_exception(PortError(error.kind, error.detail))
        for _, drain in [*self._drain_waiters, *self._written_waiters]:
            if not drain.done():
                drain.set_exception(PortError(error.kind, error.detail))


def _close_opened_fd(opening: asyncio.Future[int]) -> None:
    """After a cancelled `open`: closes the descriptor if the thread managed to open it."""
    if opening.cancelled() or opening.exception() is not None:
        return
    _close_quietly(opening.result())
