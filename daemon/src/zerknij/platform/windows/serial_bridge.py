"""Bridge from a blocking serial port (pyserial on Windows) to `SerialPortHandle`, pure (tested on
every system against a fake port).

The Proactor loop on Windows has no `add_reader`/`add_writer`, so a reader thread and a writer
thread do the blocking calls. Who owns what:

- The loop owns the handle's state: `pending`, `written`, `last_progress`, the error, the
  waiters' futures. Only the loop changes them, so between two `await`s they do not move, as on
  Linux (`end_mark` read after `write` is stable, `written + pending` too).
- The threads share with the loop, under one lock, only the outgoing queue, the incoming bytes
  and the stop flag. They reach loop state only through `call_soon_threadsafe`: progress, new
  data and failures are callbacks that run on the loop.

`write` puts bytes into the outgoing queue immediately, without `await`, and wakes the writer
thread; the privacy gate of the USB session relies on this. The writer hands at most
`WRITE_CHUNK` bytes per call to the port and reports each step to the loop, which only then moves
them from `pending` to `written` (so `pending` may include bytes the driver took a moment ago).
The reader stops reading while `INBOX_LIMIT` bytes wait for `read`, so the driver holds the rest.

Errors: an `OSError` from the port maps through `io_error` by its `winerror`; any other exception
is `PortError("io", "reader"|"writer")`, logged with its class name only. Data is never logged.
The first error stops both threads; it reaches the loop as a callback and, before that, the next
call on the handle (through `_check_usable`).

Closing: `close` and `aclose` discard the queue, stop both threads, cancel the blocked read and
write (again every `_CANCEL_RETRY_S`, since a cancel ends only the call that is blocked at that
moment), join the threads for at most `JOIN_TIMEOUT_S` together and then close the port. A thread
that is still alive after that (a driver that ignores the cancel) is logged; it is a daemon
thread and exits on its own when the blocked call returns, without touching the closed handle.

`BlockingPort.flush` is not called: a write returns only when the driver has taken the bytes, so
`written` is already what `aclose` waits for, and pyserial's `flush` polls the driver's queue
without a bound and without honouring `cancel_write`.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Protocol

import structlog

from zerknij.platform.serial import PortError
from zerknij.platform.windows.serial_logic import io_error

log = structlog.get_logger()

READ_CHUNK = 64 * 1024
WRITE_CHUNK = 64 * 1024
# Bytes received but not yet taken by `read`, above which the reader thread waits.
INBOX_LIMIT = 1024 * 1024
# `close` waits this long for both threads together.
JOIN_TIMEOUT_S = 1.0
# How often `close` repeats the cancels while a thread is still alive.
_CANCEL_RETRY_S = 0.02
# Pause after a write that took nothing, so that a port without a write timeout does not spin.
_IDLE_WRITE_S = 0.01

READER = "reader"
WRITER = "writer"


class BlockingPort(Protocol):
    """Open port with blocking calls (pyserial's `Serial` on Windows, wrapped by the adapter).

    Errors are `OSError`-like with `winerror` (`None` when unknown). `cancel_read` and
    `cancel_write` may be called from another thread and end the read or write blocked at that
    moment.
    """

    def read(self, size: int) -> bytes:
        """At most `size` bytes; blocks up to the port's own timeout and may return `b""`."""
        ...

    def write(self, data: bytes) -> int:
        """Number of bytes the driver has taken (0 after a timeout or a cancel)."""
        ...

    def flush(self) -> None: ...

    def cancel_read(self) -> None: ...

    def cancel_write(self) -> None: ...

    def close(self) -> None: ...


class ThreadedSerialPort:
    """`SerialPortHandle` over a `BlockingPort`: a reader and a writer thread bridged to `loop`.

    Every method is called on `loop`'s thread. The threads start here and end in `close`/`aclose`.
    """

    def __init__(self, port: BlockingPort, loop: asyncio.AbstractEventLoop) -> None:
        self._port = port
        self._loop = loop
        # Loop state (only the loop thread touches it).
        self._closed = False
        self._closing = False
        self._error: PortError | None = None
        self._pending = 0
        self._written = 0
        self._reading = False
        self._read_waiter: asyncio.Future[None] | None = None
        self._drain_waiters: list[tuple[int, asyncio.Future[None]]] = []
        self._written_waiters: list[tuple[int, asyncio.Future[None]]] = []
        self.last_progress = time.monotonic()
        # Shared with the threads, under `_cond`.
        self._cond = threading.Condition()
        self._out: deque[bytes] = deque()
        self._out_offset = 0
        self._inbox = bytearray()
        self._stopping = False
        # Set once by the first failing thread; read by the loop without the lock.
        self._thread_error: PortError | None = None
        self._threads = (
            threading.Thread(target=self._read_loop, name="zerknij-serial-read", daemon=True),
            threading.Thread(target=self._write_loop, name="zerknij-serial-write", daemon=True),
        )
        for thread in self._threads:
            thread.start()

    @property
    def pending(self) -> int:
        """Bytes in the daemon's buffer, not yet handed to the driver (as reported to the loop)."""
        return self._pending

    @property
    def written(self) -> int:
        """Bytes handed to the driver since the port was opened."""
        return self._written

    @property
    def end_mark(self) -> int:
        """Position of the buffer end in the stream: `written + pending`.

        Read right after `write`, it points to the end of the written bytes;
        `wait_written(end_mark)` waits until all of them reach the driver.
        """
        return self._written + self._pending

    # --- reading ---

    async def read(self) -> bytes:
        """Waits for data from the reader thread and returns what is available (non-empty).

        One caller reads at a time. The thread only wakes `read`; `read` takes the bytes after
        waking up, so cancellation never loses them. After an error, the error.
        """
        self._check_usable()
        if self._reading:
            raise RuntimeError("ThreadedSerialPort.read już czeka")
        self._reading = True
        try:
            while True:
                self._check_usable()
                data = self._take_inbox()
                if data:
                    return data
                waiter: asyncio.Future[None] = self._loop.create_future()
                self._read_waiter = waiter
                try:
                    await waiter
                finally:
                    self._read_waiter = None
        finally:
            self._reading = False

    def _take_inbox(self) -> bytes:
        with self._cond:
            data = bytes(self._inbox)
            if data:
                self._inbox.clear()
                self._cond.notify_all()  # the reader thread may be waiting for room
        return data

    def _on_data(self) -> None:
        """Loop callback: the reader thread has put bytes into the inbox."""
        waiter = self._read_waiter
        if waiter is not None and not waiter.done():
            waiter.set_result(None)

    # --- writing ---

    def write(self, data: bytes) -> None:
        """Puts bytes into the buffer immediately and synchronously; the writer thread sends them.

        A closed port, one being closed (`aclose`) or one after an error gives `PortError`. An empty
        buffer refilled by a write sets `last_progress` to now, so that the time without progress is
        counted from that moment.
        """
        self._check_usable()
        if self._closing:
            raise PortError("io", "closed")
        if not data:
            return
        chunk = bytes(data)
        if self._pending == 0:
            self.last_progress = time.monotonic()
        self._pending += len(chunk)
        with self._cond:
            self._out.append(chunk)
            self._cond.notify_all()

    def _on_progress(self, count: int, at: float) -> None:
        """Loop callback: the writer thread handed `count` bytes to the driver at `at`."""
        if self._closed or self._error is not None:
            return
        self._pending -= count
        self._written += count
        self.last_progress = max(self.last_progress, at)
        self._wake_waiters()

    async def drain_below(self, limit: int) -> None:
        """Waits until the buffer holds fewer than `limit` bytes (`drain_below(1)`: empty buffer).

        A port error or closing interrupts the wait with `PortError`.
        """
        if limit < 1:
            raise ValueError("limit musi być dodatni")
        self._check_usable()
        if self._pending < limit:
            return
        await self._wait(self._drain_waiters, limit)

    async def wait_written(self, mark: int) -> None:
        """Waits until the driver has received bytes up to stream position `mark` (`end_mark`).

        A port error or closing interrupts the wait with `PortError`.
        """
        self._check_usable()
        if self._written >= mark:
            return
        await self._wait(self._written_waiters, mark)

    async def _wait(self, waiters: list[tuple[int, asyncio.Future[None]]], value: int) -> None:
        waiter: asyncio.Future[None] = self._loop.create_future()
        entry = (value, waiter)
        waiters.append(entry)
        try:
            await waiter
        finally:
            if entry in waiters:
                waiters.remove(entry)

    def _wake_waiters(self) -> None:
        for limit, waiter in self._drain_waiters:
            if self._pending < limit and not waiter.done():
                waiter.set_result(None)
        for mark, waiter in self._written_waiters:
            if self._written >= mark and not waiter.done():
                waiter.set_result(None)

    # --- exclusive mode and closing ---

    def set_exclusive(self) -> None:
        """Nothing to do: a COM port is exclusive by nature (another open is access denied,
        `busy`)."""
        self._check_usable()

    async def aclose(self, timeout: float) -> None:  # noqa: ASYNC109 (limit from contract D4)
        """Closes the port after sending what was already written, at most `timeout` seconds.

        Waits until `written` reaches the `end_mark` from the start of `aclose`; what is still
        unsent after the limit is discarded. From the start of `aclose`, `write` gives `PortError`.
        A port error interrupts the wait and closes the port at once. Joining the threads and
        closing the port run in a worker thread. Idempotent.
        """
        if self._closed or self._closing:
            return
        self._closing = True
        try:
            async with asyncio.timeout(timeout):
                await self.wait_written(self.end_mark)
        except (TimeoutError, PortError):
            pass
        if self._closed:
            return
        self._shutdown()
        await asyncio.to_thread(self._release)

    def close(self) -> None:
        """Closes the port at once (idempotent): the error and disconnect path.

        Discards the buffer, cancels the blocked read and write, joins both threads (at most
        `JOIN_TIMEOUT_S`, on the loop) and closes the port. Callers waiting in `read`,
        `drain_below` and `wait_written` get `PortError("io", "closed")`.
        """
        if self._closed:
            return
        self._shutdown()
        self._release()

    def _shutdown(self) -> None:
        """Loop side of closing: stops the threads, discards the buffers, rejects the waiters."""
        self._closed = True
        self._closing = True
        self._stop_threads()
        self._pending = 0
        self._reject_waiters(PortError("io", "closed"))

    def _release(self) -> None:
        """Cancels the blocked calls until both threads end (at most `JOIN_TIMEOUT_S`), then closes
        the port. Blocking: on the loop from `close`, in a worker thread from `aclose`."""
        deadline = time.monotonic() + JOIN_TIMEOUT_S
        while True:
            alive = [thread for thread in self._threads if thread.is_alive()]
            remaining = deadline - time.monotonic()
            if not alive or remaining <= 0:
                break
            self._cancel_io()
            alive[0].join(min(_CANCEL_RETRY_S, remaining))
        if alive:
            log.warning("serial_bridge_threads_stuck", threads=[thread.name for thread in alive])
        try:
            self._port.close()
        except Exception as exc:
            log.warning("serial_bridge_close_failed", error=type(exc).__name__)

    def _cancel_io(self) -> None:
        for cancel in (self._port.cancel_read, self._port.cancel_write):
            try:
                cancel()
            except Exception as exc:
                log.warning("serial_bridge_cancel_failed", error=type(exc).__name__)

    def _stop_threads(self) -> None:
        with self._cond:
            self._stopping = True
            self._out.clear()
            self._out_offset = 0
            self._inbox.clear()
            self._cond.notify_all()

    # --- state ---

    def _check_usable(self) -> None:
        if self._closed:
            raise PortError("io", "closed")
        if self._error is None and self._thread_error is not None:
            self._fail(self._thread_error)  # the loop callback has not run yet
        if self._error is not None:
            raise PortError(self._error.kind, self._error.detail)

    def _fail(self, error: PortError) -> None:
        """Loop side of the first error: the port is unusable until closed, waiters get the
        error."""
        if self._error is not None or self._closed:
            return
        self._error = error
        self._stop_threads()
        self._reject_waiters(error)

    def _reject_waiters(self, error: PortError) -> None:
        waiter = self._read_waiter
        if waiter is not None and not waiter.done():
            waiter.set_exception(PortError(error.kind, error.detail))
        for _, other in [*self._drain_waiters, *self._written_waiters]:
            if not other.done():
                other.set_exception(PortError(error.kind, error.detail))

    # --- threads ---

    def _post(self, callback: Callable[..., None], *args: object) -> bool:
        """Runs `callback` on the loop; `False` when the loop is closed."""
        try:
            self._loop.call_soon_threadsafe(callback, *args)
        except RuntimeError:
            return False
        return True

    def _read_loop(self) -> None:
        try:
            while True:
                with self._cond:
                    while not self._stopping and len(self._inbox) >= INBOX_LIMIT:
                        self._cond.wait()
                    if self._stopping:
                        return
                data = self._port.read(READ_CHUNK)
                if not data:
                    continue
                with self._cond:
                    if self._stopping:
                        return
                    self._inbox += data
                if not self._post(self._on_data):
                    return
        except BaseException as exc:
            self._thread_failed(READER, exc)

    def _write_loop(self) -> None:
        try:
            while True:
                with self._cond:
                    while not self._stopping and not self._out:
                        self._cond.wait()
                    if self._stopping:
                        return
                    start = self._out_offset
                    piece = self._out[0][start : start + WRITE_CHUNK]
                count = max(0, min(self._port.write(piece), len(piece)))
                at = time.monotonic()
                with self._cond:
                    if self._stopping:
                        return
                    if count == 0:
                        self._cond.wait(_IDLE_WRITE_S)
                        continue
                    # Only this thread removes from the queue, and only the stop flag clears
                    # it, so the head is still the chunk the piece came from.
                    self._out_offset += count
                    if self._out_offset >= len(self._out[0]):
                        self._out.popleft()
                        self._out_offset = 0
                if not self._post(self._on_progress, count, at):
                    return
        except BaseException as exc:
            self._thread_failed(WRITER, exc)

    def _thread_failed(self, role: str, exc: BaseException) -> None:
        """First error in a thread: stops both threads and reports the error to the loop.

        An error after the stop (a cancelled call, the other thread's error) is the result of
        closing or of the first error, and is dropped.
        """
        if isinstance(exc, OSError):
            winerror = getattr(exc, "winerror", None)
            error = io_error(winerror if isinstance(winerror, int) else None)
        else:
            log.error("serial_bridge_thread_failed", thread=role, error=type(exc).__name__)
            error = PortError("io", role)
        with self._cond:
            if self._stopping:
                return
            self._stopping = True
            self._out.clear()
            self._out_offset = 0
            self._cond.notify_all()
            self._thread_error = error
        if not self._post(self._fail, error):
            log.warning("serial_bridge_error_after_loop_closed", thread=role)
