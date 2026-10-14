"""Client transport over USB: one session with the display board (`ClientTransport` from
`api/transport.py`).

Fail-closed contract like the WebSocket one: `send_text` encodes the frame and writes it into the
port buffer (`SerialPortHandle.write`, synchronously) before it first yields control to the loop.
Only then does it wait until fewer than `SEND_WAIT_BELOW` bytes remain in the buffer (not counting
the cover-art frame).

Ending the session (`UsbTransport.end`) is synchronous: the transport is closed at once
(`ClientConnection.send` will send nothing more), the `end` frame goes into the port buffer without
the send lock, and the wait in `send_text` is interrupted with `ConnectionError`. Thanks to that, a
board that does not receive will not hold up the end of the session or the daemon stop (note D2a:
`ClientConnection.send` holds the send lock while waiting for the buffer).
"""

from __future__ import annotations

import asyncio
import re
from collections import deque
from collections.abc import AsyncIterator, Callable

import structlog

from zerknij.platform.serial import PortError, SerialPortHandle
from zerknij.usblink.frames import MAX_TEXT_BYTES, End, FrameType, encode_frame

log = structlog.get_logger(__name__)

# Daemon output buffer (link contract): without the cover-art frame while sending.
OUT_BUFFER_MAX = 512 * 1024
# `send_text` returns when fewer bytes (without the cover art) remain in the buffer.
SEND_WAIT_BELOW = 256 * 1024
# Messages from the board waiting for `ClientConnection` (beyond that the port reader waits).
INCOMING_MAX = 32

# `end` codes (link contract) and reasons in logs.
CODE_STOP = 4001
CODE_INTERNAL = 1011
CODE_DEAD = 1006
CODE_BAD_FRAMES = 1002
CODE_OVERFLOW = 1009
_CLOSE_REASONS = {CODE_STOP: "stop", CODE_INTERNAL: "internal"}

# Exception messages come from constants only (they end up in the `client_connection_error` log).
_CLOSED = "sesja USB zakończona"
_PORT_FAILED = "błąd portu USB"

_MESSAGE_TYPE = re.compile(rb'"type"\s*:\s*"([a-z_]{1,32})"')


class BufferFull(Exception):
    """The output buffer (without cover art and the text frame being sent) already holds
    `OUT_BUFFER_MAX` B.
    """


class OutBuffer:
    """Output buffer of the port with a limit; the cover-art frame is outside the limit.

    The cover art goes into the buffer only when it is empty, so it always stands at the head of the
    queue. Cover-art bytes not yet sent are `art_end - port.written`.

    Limit: a write is rejected (`BufferFull`) when `OUT_BUFFER_MAX` bytes are already waiting in the
    buffer, not counting the cover art and the text frame whose sending `send_text` is currently
    waiting on (`write(..., text=True)` until `release_text`). A buffer counted this way holds, in
    normal traffic, at most `SEND_WAIT_BELOW` (the rest of the previous text, after which
    `send_text` returned) plus small control frames, so a ping, a cover-art reply or a greeting
    after the largest message do not cause a false 1009. The limit is reached by a board that floods
    the daemon with requests (cover art, greetings) and does not receive the replies.
    """

    def __init__(self, port: SerialPortHandle) -> None:
        self.port = port
        self._art_end = 0
        # Text frame during `send_text`: start and end positions in the port stream.
        self._text_start = 0
        self._text_end = 0

    def _art_unsent(self) -> int:
        return max(0, self._art_end - self.port.written)

    def _text_unsent(self) -> int:
        return max(0, self._text_end - max(self.port.written, self._text_start))

    def queued(self) -> int:
        """Bytes in the buffer outside the cover-art frame."""
        return self.port.pending - self._art_unsent()

    def write(self, frame: bytes, *, text: bool = False) -> int:
        """Frame with the buffer limit; returns the position of its end (the port's `end_mark`).

        `text=True`: a `send_text` frame, outside the limit until `release_text`.
        """
        if self.queued() - self._text_unsent() >= OUT_BUFFER_MAX:
            raise BufferFull
        start = self.port.end_mark
        mark = self.write_unchecked(frame)
        if text:
            self._text_start, self._text_end = start, mark
        return mark

    def release_text(self) -> None:
        """`send_text` returned or abandoned the wait: the rest of the frame counts toward the
        limit again.
        """
        self._text_start = self._text_end = 0

    def write_unchecked(self, frame: bytes) -> int:
        """Frame without a limit (greetings before the session, `end`, the last snapshot on
        stop).
        """
        self.port.write(frame)
        return self.port.end_mark

    def write_art(self, frame: bytes) -> int:
        """Cover-art frame, only into an empty buffer."""
        if self.port.pending:
            raise RuntimeError("okładka tylko do pustego bufora")
        self._art_end = self.write_unchecked(frame)
        return self._art_end

    def backlog_target(self, mark: int, below: int) -> int | None:
        """How many bytes the kernel must accept so that fewer than `below` remain before `mark`,
        outside the cover art.

        `None`: the condition is already met. The cover art always stands before `mark` (it was
        written into an empty buffer), so once the result is reached it has been fully sent.
        """
        written = self.port.written
        if mark - written - self._art_unsent() < below:
            return None
        return mark - below + 1


class Mailbox[T]:
    """Queue with a limit and closing: `put` waits for room, `get` after closing gives None."""

    def __init__(self, maxsize: int) -> None:
        self._items: deque[T] = deque()
        self._maxsize = maxsize
        self._closed = False
        self._not_empty = asyncio.Event()
        self._not_full = asyncio.Event()
        self._not_full.set()

    async def put(self, item: T) -> None:
        while not self._closed and len(self._items) >= self._maxsize:
            self._not_full.clear()
            await self._not_full.wait()
        if self._closed:
            return
        self._items.append(item)
        self._not_empty.set()

    async def get(self) -> T | None:
        while not self._closed and not self._items:
            self._not_empty.clear()
            await self._not_empty.wait()
        if self._closed:
            return None
        item = self._items.popleft()
        self._not_full.set()
        return item

    def close(self) -> None:
        self._closed = True
        self._items.clear()
        self._not_empty.set()
        self._not_full.set()


def message_type(raw: bytes) -> str:
    """Protocol message type for the log (only `[a-z_]`, no content)."""
    match = _MESSAGE_TYPE.search(raw[:64])
    return match.group(1).decode("ascii") if match else "unknown"


class UsbTransport:
    """`ClientTransport` of one USB session. Created and driven by `UsbSession`.

    `on_end(code, reason)` receives the end of the session (synchronously, once). `on_port_error`
    receives a port error noticed while writing or waiting.
    """

    def __init__(
        self,
        out: OutBuffer,
        *,
        active: Callable[[], bool],
        on_end: Callable[[int | None, str], None],
        on_port_error: Callable[[PortError], None],
    ) -> None:
        self._out = out
        self._active = active
        self._on_end = on_end
        self._on_port_error = on_port_error
        self._incoming: Mailbox[str | bytes] = Mailbox(INCOMING_MAX)
        self._closed = False
        self._close_code: int | None = None
        self._ended: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.end_mark: int | None = None  # end of the `end` frame in the port stream
        self.reason: str | None = None

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def close_code(self) -> int | None:
        return self._close_code

    @property
    def ended(self) -> asyncio.Future[None]:
        """Resolved at the end of the session (never cancelled by waiters)."""
        return self._ended

    # --- ClientTransport ---

    async def send_text(self, data: str) -> None:
        if self._closed:
            raise ConnectionResetError(_CLOSED)
        raw = data.encode("utf-8")
        if len(raw) > MAX_TEXT_BYTES:
            log.warning("usb_display_message_too_large", type=message_type(raw), size=len(raw))
            if not self._active():
                # A message built outside `active` might have hidden content (e.g. a snapshot after
                # locking): without it the board would show stale state, so the session ends.
                # `active` here is the same read as when it was built (no `await` in between).
                self.end(CODE_OVERFLOW, "message_too_large")
                raise ConnectionResetError(_CLOSED)
            return
        mark = self.write(encode_frame(FrameType.TEXT, raw), text=True)
        try:
            target = self._out.backlog_target(mark, SEND_WAIT_BELOW)
            if target is not None:
                await self._wait_written(target)
        finally:
            self._out.release_text()

    async def receive(self) -> AsyncIterator[str | bytes]:
        # No cleanup with `await` in `finally` (note D2c): the end comes through closing the
        # mailbox.
        while (item := await self._incoming.get()) is not None:
            yield item

    async def close(self, code: int, message: bytes = b"") -> None:
        self.end(code, _CLOSE_REASONS.get(code, "closed"))

    # --- for the session and the port reader ---

    async def deliver(self, item: str | bytes) -> None:
        """Message from the board for `ClientConnection`; waits when the mailbox is full."""
        await self._incoming.put(item)

    def write(self, frame: bytes, *, text: bool = False) -> int:
        """Frame with the buffer limit (synchronous). Every error as `ConnectionError`.

        Overflow ends the session with code 1009, a port error ends it without `end` (note D2b:
        `ClientHub.serve` catches only `ConnectionError`).
        """
        if self._closed:
            raise ConnectionResetError(_CLOSED)
        try:
            return self._out.write(frame, text=text)
        except BufferFull:
            self.end(CODE_OVERFLOW, "overflow")
            raise ConnectionResetError(_CLOSED) from None
        except PortError as exc:
            self.fail(exc)
            raise ConnectionResetError(_PORT_FAILED) from None

    def fail(self, exc: PortError) -> None:
        """Port error: the session ends without an `end` frame."""
        self._on_port_error(exc)
        self.end(None, "port_error")

    def end(self, code: int | None, reason: str) -> None:
        """End of the session (idempotent, synchronous): `end(code)` straight into the port buffer.

        Without the send lock and without the buffer limit: the frame lands behind everything
        already waiting. `code=None` ends without a frame (new greeting, port error).
        """
        if self._closed:
            return
        self._closed = True
        self._close_code = code
        self.reason = reason
        if code is not None:
            try:
                self.end_mark = self._out.write_unchecked(
                    encode_frame(FrameType.END, End(code).pack())
                )
            except PortError:
                pass
        self._incoming.close()
        if not self._ended.done():
            self._ended.set_result(None)
        self._on_end(code, reason)

    def stop(self, redacted_snapshot: Callable[[], str]) -> None:
        """Daemon stop: the last snapshot without content and `end(4001)`, without waiting.

        When `ClientHub.close_all` managed to do this itself, the transport is already closed and
        nothing happens. Otherwise (e.g. `end_session` waits on the send lock held by a slow board)
        both frames go into the buffer at once, and the waiting `send_text` gets `ConnectionError`
        and releases the lock.
        """
        if self._closed:
            return
        raw = redacted_snapshot().encode("utf-8")
        if len(raw) <= MAX_TEXT_BYTES:
            try:
                self._out.write_unchecked(encode_frame(FrameType.TEXT, raw))
            except PortError:
                pass
        self.end(CODE_STOP, "stop")

    async def _wait_written(self, target: int) -> None:
        """Waits for the send to `target`; the end of the session interrupts the wait with
        `ConnectionError`.
        """
        waiter = asyncio.ensure_future(self._out.port.wait_written(target))
        try:
            await asyncio.wait((waiter, self._ended), return_when=asyncio.FIRST_COMPLETED)
        finally:
            if not waiter.done():
                waiter.cancel()
        if waiter.done() and not waiter.cancelled():
            exc = waiter.exception()
            if isinstance(exc, PortError):
                self.fail(exc)
                raise ConnectionResetError(_PORT_FAILED)
        if self._closed:
            raise ConnectionResetError(_CLOSED)
