"""One session with the display board after the handshake: protocol client, heartbeat, cover art,
write guard.

The session lives on the board's open port (`link._BoardPort`), which reads the port and passes it
the frames. The protocol client is a plain `ClientConnection` from `ClientHub.serve`, so the privacy
gate is the same as for the WebSocket.

The end of the session is `UsbTransport.end`: it synchronously closes the transport, appends
`end(code)` to the buffer and wakes `run`, which cancels the session tasks and waits for `end` to be
sent for at most `close_flush_s`.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import structlog

from zerknij.api.clients import ClientHub
from zerknij.api.media_art import ArtError, MediaArt
from zerknij.api.protocol import SnapshotMsg
from zerknij.platform.serial import PortError
from zerknij.usblink.frames import (
    ArtReply,
    FrameType,
    HelloReply,
    HelloStatus,
    Ping,
    encode_frame,
)
from zerknij.usblink.transport import (
    CODE_BAD_FRAMES,
    CODE_DEAD,
    CODE_INTERNAL,
    Mailbox,
    OutBuffer,
    UsbTransport,
)

log = structlog.get_logger(__name__)

# Cover-art requests waiting in the daemon (the ESP sends at most 4 at a time); beyond that the
# reader waits.
ART_QUEUE_MAX = 8
_ART_STATUSES = frozenset({404, 502})


@dataclass(frozen=True)
class UsbTiming:
    """Link timings (link contract, "Timings and counters" table); shortened in tests."""

    scan_interval_s: float = 2.0
    handshake_timeout_s: float = 3.0
    ping_interval_s: float = 2.0
    pong_timeout_s: float = 5.0
    write_stall_s: float = 5.0
    bad_frames_max: int = 5
    bad_frames_window_s: float = 10.0
    probe_retry_s: tuple[float, ...] = (5.0, 10.0, 30.0, 60.0)
    close_flush_s: float = 1.0


class UsbSession:
    """Session on the port after `hello_reply(ok)`.

    `on_end(session, code, reason)` receives the end of the session synchronously (once),
    `on_port_error` a port error. `board_done` is the future of the port's end: it interrupts the
    wait for `end` to be sent, because the port is closing anyway.
    """

    def __init__(
        self,
        hub: ClientHub,
        art: MediaArt,
        out: OutBuffer,
        timing: UsbTiming,
        *,
        board_done: asyncio.Future[Any],
        on_end: Callable[[UsbSession, int | None, str], None],
        on_port_error: Callable[[PortError], None],
    ) -> None:
        self._hub = hub
        self._art = art
        self._out = out
        self._timing = timing
        self._board_done = board_done
        self._on_end = on_end
        self.transport = UsbTransport(
            out, active=hub.active, on_end=self._ended, on_port_error=on_port_error
        )
        self._pong = asyncio.Event()
        self._ping_seq = 0
        self._art_requests: Mailbox[int] = Mailbox(ART_QUEUE_MAX)
        self._bad_frames: deque[float] = deque()

    @property
    def ending(self) -> bool:
        return self.transport.closed

    # --- input from the port reader ---

    async def deliver_text(self, payload: bytes) -> None:
        try:
            item: str | bytes = payload.decode("utf-8")
        except UnicodeDecodeError:
            item = payload  # ClientConnection will answer `bad_message`
        await self.transport.deliver(item)

    async def request_art(self, seq: int) -> None:
        await self._art_requests.put(seq)

    def on_pong(self, seq: int) -> None:
        if seq == self._ping_seq:
            self._pong.set()

    def on_bad_frame(self) -> None:
        """Broken frame after the handshake: `bad_frames_max` within the window ends the session
        with code 1002.
        """
        now = time.monotonic()
        self._bad_frames.append(now)
        while self._bad_frames and now - self._bad_frames[0] > self._timing.bad_frames_window_s:
            self._bad_frames.popleft()
        if len(self._bad_frames) >= self._timing.bad_frames_max:
            self.transport.end(CODE_BAD_FRAMES, "bad_frames")

    def reply_hello(self, attempt: int) -> None:
        """Repeated `hello_reply(ok)` for a duplicated greeting (session unchanged)."""
        try:
            self.transport.write(
                encode_frame(FrameType.HELLO_REPLY, HelloReply(HelloStatus.OK, attempt).pack())
            )
        except ConnectionError:
            pass

    def stop(self) -> None:
        """Daemon stop: the last snapshot without content and `end(4001)` (without waiting)."""
        self.transport.stop(self._redacted_snapshot)

    def _redacted_snapshot(self) -> str:
        return SnapshotMsg(topics=self._hub.projected(None, active=False)).model_dump_json()

    def _ended(self, code: int | None, reason: str) -> None:
        self._art_requests.close()
        self._on_end(self, code, reason)

    # --- run ---

    async def run(self) -> bool:
        """Until the end of the session; result: whether `end` managed to go out (False: the
        board does not receive).
        """
        tasks = [
            asyncio.create_task(self._serve()),
            asyncio.create_task(self._pulse()),
            asyncio.create_task(self._art_worker()),
            asyncio.create_task(self._watch_writes()),
        ]
        try:
            # `wait`, not `await`: cancelling `run` must not cancel the transport's future.
            await asyncio.wait((self.transport.ended,))
        finally:
            self.transport.end(None, "cancelled")  # does nothing after a regular end
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return await self._flush()

    async def _serve(self) -> None:
        try:
            await self._hub.serve(self.transport)
        except Exception as exc:
            # Without the exception text (it may carry topic data).
            log.error("usb_display_serve_failed", error=type(exc).__name__)
        # `serve` returns only after the transport is closed; otherwise it is an internal error.
        self.transport.end(CODE_INTERNAL, "internal")

    async def _pulse(self) -> None:
        """`ping` every `ping_interval_s`, the next one only after the previous one's pong.

        The time for the pong counts from the moment the ping bytes reached the kernel: a ping
        behind a large cover-art frame waits in the buffer, and the lack of write progress is caught
        by `_watch_writes`.
        """
        loop = asyncio.get_running_loop()
        port = self._out.port
        next_at = loop.time() + self._timing.ping_interval_s
        while True:
            await asyncio.sleep(max(0.0, next_at - loop.time()))
            self._ping_seq = (self._ping_seq + 1) & 0xFFFFFFFF
            self._pong.clear()
            try:
                mark = self.transport.write(
                    encode_frame(FrameType.PING, Ping(self._ping_seq).pack())
                )
            except ConnectionError:
                return
            next_at = loop.time() + self._timing.ping_interval_s
            try:
                await port.wait_written(mark)
            except PortError as exc:
                self.transport.fail(exc)
                return
            try:
                await asyncio.wait_for(self._pong.wait(), self._timing.pong_timeout_s)
            except TimeoutError:
                self.transport.end(CODE_DEAD, "no_pong")
                return

    async def _watch_writes(self) -> None:
        """No write progress for `write_stall_s` with a non-empty buffer: code 1006."""
        port = self._out.port
        stall = self._timing.write_stall_s
        while True:
            await asyncio.sleep(stall / 5)
            if port.pending > 0 and time.monotonic() - port.last_progress >= stall:
                self.transport.end(CODE_DEAD, "write_stall")
                return

    async def _art_worker(self) -> None:
        while (seq := await self._art_requests.get()) is not None:
            try:
                await self._answer_art(seq)
            except ConnectionError:
                return

    async def _answer_art(self, seq: int) -> None:
        """Cover art one at a time (link contract, "Cover art"); session state at the moment of
        writing to the buffer.
        """
        if not self._hub.active():
            self._reply_art(seq, 423)
            return
        try:
            data, content_type = await self._art.get()
            payload = ArtReply(seq, 200, content_type, data).pack()
        except ArtError as error:
            self._reply_art(seq, error.status if error.status in _ART_STATUSES else 502)
            return
        except Exception as exc:  # ValueError from `pack` or an unexpected source error
            log.warning("usb_display_art_failed", error=type(exc).__name__)
            self._reply_art(seq, 502)
            return
        # Encoding outside the event loop; the frame does not depend on session state, the decision
        # is below.
        frame = await asyncio.to_thread(encode_frame, FrameType.ART_REPLY, payload)
        port = self._out.port
        try:
            while port.pending > 0:  # cover art only into an empty buffer
                await port.drain_below(1)
        except PortError as exc:
            self.transport.fail(exc)
            raise ConnectionResetError("błąd portu USB") from None
        # No `await` from here to the write: session state from the moment of writing (fail-closed).
        if self.transport.closed:
            raise ConnectionResetError("sesja USB zakończona")
        if not self._hub.active():
            self._reply_art(seq, 423)
            return
        try:
            self._out.write_art(frame)
        except PortError as exc:
            self.transport.fail(exc)
            raise ConnectionResetError("błąd portu USB") from None

    def _reply_art(self, seq: int, status: int) -> None:
        """Reply without an image; outside `active` always 423 (checked at the moment of
        writing).
        """
        if not self._hub.active():
            status = 423
        self.transport.write(
            encode_frame(FrameType.ART_REPLY, ArtReply(seq, status, "", b"").pack())
        )

    async def _flush(self) -> bool:
        mark = self.transport.end_mark
        if mark is None or self._board_done.done():
            return True
        waiter = asyncio.ensure_future(self._out.port.wait_written(mark))
        try:
            await asyncio.wait(
                (waiter, self._board_done),
                timeout=self._timing.close_flush_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            if not waiter.done():
                waiter.cancel()
        if waiter.done() and not waiter.cancelled():
            waiter.exception()  # the port error is handled by the reader; here only retrieved
            return True
        return self._board_done.done()
