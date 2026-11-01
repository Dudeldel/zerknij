"""Fake blocking serial port for the threaded bridge (`serial_bridge.BlockingPort`), thread-safe.

It mimics pyserial on Windows: `read` blocks up to its own timeout and may return `b""`, `write`
returns the number of bytes taken. `cancel_read` and `cancel_write` behave like `CancelIoEx`:
they end only the call that is blocked at that moment, not a later one. Writes can be held (the
board does not receive; no write timeout, the worst case), limited per call (partial writes) or
made to fail; reads can be fed or made to fail. Errors carry `winerror` as pyserial's adapter
passes it on.
"""

import threading
import time


class FakeWinError(OSError):
    """`OSError` with a Windows error code (the attribute exists on every system)."""

    def __init__(self, winerror: int) -> None:
        super().__init__(f"fake winerror {winerror}")
        self.winerror = winerror


class FakeBlockingPort:
    def __init__(self, read_timeout: float = 0.05) -> None:
        self.read_timeout = read_timeout
        self._cond = threading.Condition()
        self._input = bytearray()
        self._received = bytearray()
        self._held = False
        self._write_limit: int | None = None
        self._read_error: BaseException | None = None
        self._write_error: BaseException | None = None
        self._ignore_cancel = False
        self._read_cancels = 0
        self._write_cancels = 0
        self._blocked_reads = 0
        self._blocked_writes = 0
        self.read_calls = 0
        self.write_sizes: list[int] = []
        self.cancel_read_calls = 0
        self.cancel_write_calls = 0
        self.flush_calls = 0
        self.close_calls = 0

    # --- test side ---

    def feed(self, data: bytes) -> None:
        """Bytes from the board, returned by the next `read` calls."""
        with self._cond:
            self._input += data
            self._cond.notify_all()

    def hold_writes(self) -> None:
        """`write` blocks until `release_writes` or a cancel (the board does not receive)."""
        with self._cond:
            self._held = True

    def release_writes(self) -> None:
        with self._cond:
            self._held = False
            self._cond.notify_all()

    def limit_writes(self, limit: int | None) -> None:
        """At most `limit` bytes per `write` call (partial writes)."""
        with self._cond:
            self._write_limit = limit

    def fail_read(self, error: BaseException) -> None:
        with self._cond:
            self._read_error = error
            self._cond.notify_all()

    def fail_write(self, error: BaseException) -> None:
        with self._cond:
            self._write_error = error
            self._cond.notify_all()

    def ignore_cancel(self) -> None:
        """Blocked calls no longer end on a cancel (a driver that does not honour it)."""
        with self._cond:
            self._ignore_cancel = True

    def unblock(self) -> None:
        """Ends every blocked call, for teardown after `ignore_cancel`."""
        with self._cond:
            self._ignore_cancel = False
            self._held = False
            self._read_cancels += 1
            self._write_cancels += 1
            self._cond.notify_all()

    @property
    def received(self) -> bytes:
        """Bytes the board has received."""
        with self._cond:
            return bytes(self._received)

    @property
    def unread(self) -> int:
        """Fed bytes not yet returned by `read`."""
        with self._cond:
            return len(self._input)

    @property
    def blocked_reads(self) -> int:
        with self._cond:
            return self._blocked_reads

    @property
    def blocked_writes(self) -> int:
        with self._cond:
            return self._blocked_writes

    @property
    def closed(self) -> bool:
        with self._cond:
            return self.close_calls > 0

    # --- BlockingPort ---

    def read(self, size: int) -> bytes:
        with self._cond:
            self.read_calls += 1
            cancels = self._read_cancels
            deadline = time.monotonic() + self.read_timeout
            self._blocked_reads += 1
            try:
                while True:
                    if self._read_error is not None:
                        raise self._read_error
                    if self._input:
                        data = bytes(self._input[:size])
                        del self._input[:size]
                        return data
                    if cancels != self._read_cancels and not self._ignore_cancel:
                        return b""
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 and not self._ignore_cancel:
                        return b""
                    self._cond.wait(remaining if remaining > 0 else self.read_timeout)
            finally:
                self._blocked_reads -= 1

    def write(self, data: bytes) -> int:
        with self._cond:
            cancels = self._write_cancels
            self._blocked_writes += 1
            try:
                while True:
                    if self._write_error is not None:
                        raise self._write_error
                    if cancels != self._write_cancels and not self._ignore_cancel:
                        return 0
                    if not self._held:
                        break
                    self._cond.wait()
            finally:
                self._blocked_writes -= 1
            count = len(data) if self._write_limit is None else min(len(data), self._write_limit)
            self._received += data[:count]
            self.write_sizes.append(count)
            return count

    def flush(self) -> None:
        with self._cond:
            self.flush_calls += 1

    def cancel_read(self) -> None:
        with self._cond:
            self.cancel_read_calls += 1
            self._read_cancels += 1
            self._cond.notify_all()

    def cancel_write(self) -> None:
        with self._cond:
            self.cancel_write_calls += 1
            self._write_cancels += 1
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self.close_calls += 1
            self._cond.notify_all()
