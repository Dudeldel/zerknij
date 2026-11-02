"""Link to the display board over USB: scanning, handshake, sessions (ESP display plan, D4).

Who does what:
- `UsbDisplayLink` asks for board ports every `scan_interval_s` (`SerialPorts.candidates`) and
  for every new board port starts a port task: open, `_BoardPort.run`, close, retries according
  to `probe_retry_s`.
- `_BoardPort` is the only reader of the port. Until the first valid `hello_device` it writes
  nothing (foreign `303a:1001` devices do not get a single byte), then it answers greetings
  and runs sessions (`UsbSession`). The port stays open between sessions.
- Stop (`close`): every session immediately gets the last snapshot without content and
  `end(4001)` (if `ClientHub.close_all` did not do it first), then the port is closed by
  `aclose` with a limit; the whole thing fits within `server.STOP_MAX_S`.
- Release (`port_released`, for flashing the board): the ports are closed as on a stop and no
  probe starts until the release ends; then scanning resumes at the next scan.
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import math
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import structlog

from zerknij.api import server
from zerknij.api.clients import ClientHub
from zerknij.api.media_art import MediaArt
from zerknij.core.clock import Clock, SystemClock
from zerknij.platform.serial import PortCandidate, PortError, SerialPortHandle, SerialPorts
from zerknij.sources.health import DisplayUsbHealth
from zerknij.usblink import frames
from zerknij.usblink.frames import (
    DAEMON_MAX_PAYLOAD,
    LINK_VERSION,
    ArtRequest,
    Frame,
    FrameDecoder,
    FrameError,
    FrameType,
    HelloDevice,
    HelloReply,
    HelloStatus,
    Pong,
    encode_frame,
)
from zerknij.usblink.session import UsbSession, UsbTiming
from zerknij.usblink.transport import OUT_BUFFER_MAX, OutBuffer

__all__ = ["OUT_BUFFER_MAX", "UsbDisplayLink", "UsbTiming", "safe_firmware"]

log = structlog.get_logger(__name__)

Problem = Literal["permission", "version"]
DEFAULT_TIMING = UsbTiming()


def safe_firmware(value: str | None) -> str | None:
    """Firmware version for `health` and logs: ASCII 0x20-0x7E, at most 32 characters."""
    if value is None:
        return None
    cleaned = "".join(ch for ch in value if 0x20 <= ord(ch) <= 0x7E)[: frames.FIRMWARE_MAX_BYTES]
    return cleaned or None


class _Outcome(enum.Enum):
    TIMEOUT = "timeout"  # no `hello_device` within `handshake_timeout_s`
    BUSY = "busy"  # another board connected
    VERSION = "version"  # incompatible link version
    PORT_ERROR = "port_error"  # I/O error or disconnect
    STALLED = "stalled"  # `end` was not sent within `close_flush_s`: the board does not receive
    CLOSING = "closing"  # daemon stop


_HANDSHAKE_FAILURES = frozenset({_Outcome.TIMEOUT, _Outcome.BUSY, _Outcome.VERSION})


@dataclass
class _ProbeState:
    failures: int = 0
    next_at: float = 0.0


class _BoardPort:
    """Open board port: reader, handshake and sessions."""

    def __init__(
        self, link: UsbDisplayLink, candidate: PortCandidate, port: SerialPortHandle
    ) -> None:
        self.link = link
        self.candidate = candidate
        self.name = str(candidate.path)
        self.port = port
        self.out = OutBuffer(port)
        self.verified = False  # `hello_reply(ok)` happened: port in exclusive mode
        self.session: UsbSession | None = None
        self.attempt: int | None = None
        self.firmware: str | None = None
        self.since = link.clock.now()
        self.error: PortError | None = None
        self._done: asyncio.Future[_Outcome] = asyncio.get_running_loop().create_future()
        self._session_tasks: set[asyncio.Task[bool]] = set()

    def finish(self, outcome: _Outcome) -> None:
        if not self._done.done():
            self._done.set_result(outcome)

    async def run(self) -> _Outcome:
        loop = asyncio.get_running_loop()
        timer = loop.call_later(self.link.timing.handshake_timeout_s, self._handshake_timeout)
        reader = asyncio.create_task(self._read())
        try:
            await asyncio.wait((self._done,))
        finally:
            self.finish(_Outcome.CLOSING)  # `run` cancelled
            timer.cancel()
            reader.cancel()
            session = self.session
            if session is not None:
                if self._done.result() is _Outcome.CLOSING:
                    session.stop()
                else:
                    session.transport.end(None, self._done.result().value)
            await asyncio.gather(reader, *self._session_tasks, return_exceptions=True)
        return self._done.result()

    def _handshake_timeout(self) -> None:
        if not self.verified:
            self.finish(_Outcome.TIMEOUT)

    def _port_failed(self, exc: PortError) -> None:
        if self.error is None:
            self.error = exc
        self.finish(_Outcome.PORT_ERROR)

    async def _read(self) -> None:
        decoder = FrameDecoder(DAEMON_MAX_PAYLOAD)
        try:
            while not self._done.done():
                data = await self.port.read()
                for item in decoder.feed(data):
                    if self._done.done():
                        return
                    await self._dispatch(item)
        except PortError as exc:
            self._port_failed(exc)
        except Exception as exc:
            # Without the exception text (it may carry frame data). The port is closed as after an
            # I/O error (without `end`): the next scan will open it anew, instead of leaving the
            # port in exclusive mode without a reader.
            log.error("usb_display_reader_failed", port=self.name, error=type(exc).__name__)
            self._port_failed(PortError("io", "reader"))

    async def _dispatch(self, item: Frame | FrameError) -> None:
        session = self.session
        if isinstance(item, FrameError):
            # Before the handshake and between sessions, broken frames are skipped without counting.
            if session is not None:
                session.on_bad_frame()
            return
        if item.type == FrameType.HELLO_DEVICE:
            hello = HelloDevice.unpack(item.payload)
            if hello is not None:
                self._on_hello(hello)
            return
        if session is None:
            return  # before the handshake only a valid `hello_device` counts
        if item.type == FrameType.TEXT:
            await session.deliver_text(item.payload)
        elif item.type == FrameType.PONG:
            pong = Pong.unpack(item.payload)
            if pong is not None:
                session.on_pong(pong.seq)
        elif item.type == FrameType.ART_REQUEST:
            request = ArtRequest.unpack(item.payload)
            if request is not None:
                await session.request_art(request.seq)
        # Unknown type or wrong data layout: skipped, not counted as errors.

    def _on_hello(self, hello: HelloDevice) -> None:
        """Handshake (link contract, "Handshake and sessions", points 1 and 2)."""
        link = self.link
        if link.closing or link.released:
            return
        session = self.session
        if session is not None:
            if hello.attempt == self.attempt:
                session.reply_hello(hello.attempt)  # duplicated greeting from the USB buffer
                return
            session.transport.end(None, "new_attempt")  # new attempt: no `end` frame
        if hello.link_version != LINK_VERSION:
            link.problem = "version"
            self._refuse(HelloStatus.VERSION, hello.attempt, _Outcome.VERSION)
            return
        if link.owner is not None and link.owner is not self:
            self._refuse(HelloStatus.BUSY, hello.attempt, _Outcome.BUSY)
            return
        try:
            self.out.write_unchecked(
                encode_frame(
                    FrameType.HELLO_REPLY, HelloReply(HelloStatus.OK, hello.attempt).pack()
                )
            )
            if not self.verified:
                self.port.set_exclusive()
        except PortError as exc:
            self._port_failed(exc)
            return
        self.verified = True
        self._start_session(hello)

    def _refuse(self, status: HelloStatus, attempt: int, outcome: _Outcome) -> None:
        try:
            self.out.write_unchecked(
                encode_frame(FrameType.HELLO_REPLY, HelloReply(status, attempt).pack())
            )
        except PortError as exc:
            self._port_failed(exc)
            return
        self.finish(outcome)

    def _start_session(self, hello: HelloDevice) -> None:
        link = self.link
        session = UsbSession(
            link.hub,
            link.art,
            self.out,
            link.timing,
            board_done=self._done,
            on_end=self._session_ended,
            on_port_error=self._port_failed,
        )
        self.session = session
        self.attempt = hello.attempt
        self.firmware = safe_firmware(hello.firmware)
        self.since = link.clock.now()
        link.session_started(self)
        task = asyncio.create_task(session.run())
        self._session_tasks.add(task)
        task.add_done_callback(self._session_done)

    def _session_ended(self, session: UsbSession, code: int | None, reason: str) -> None:
        log.info("usb_display_session_ended", port=self.name, reason=reason, code=code)
        if self.session is session:
            self.session = None
            self.attempt = None
            self.link.session_gone(self)

    def _session_done(self, task: asyncio.Task[bool]) -> None:
        self._session_tasks.discard(task)
        if task.cancelled() or task.exception() is not None:
            if not task.cancelled():
                log.error("usb_display_session_failed", error=type(task.exception()).__name__)
            return
        if not task.result():
            # `end` was not sent: the port is closed without waiting (discards old frames), the next
            # scan will open it anew.
            self.finish(_Outcome.STALLED)


class UsbDisplayLink:
    """Board scanning and USB sessions; a daemon task alongside the API server (not a source)."""

    def __init__(
        self,
        hub: ClientHub,
        art: MediaArt,
        *,
        serial: SerialPorts,
        timing: UsbTiming = DEFAULT_TIMING,
        clock: Clock | None = None,
    ) -> None:
        self.hub = hub
        self.art = art
        self.serial = serial
        self.timing = timing
        self.clock = clock or SystemClock()
        self.owner: _BoardPort | None = None
        self.problem: Problem | None = None
        # Port affected by `problem = "permission"` (path and device key).
        self._permission_port: PortCandidate | None = None
        self.closing = False
        self.released = False  # `port_released`: no probes, no open ports
        self._probes: dict[str, _ProbeState] = {}
        self._open_errors: dict[str, str] = {}
        self._tasks: dict[Path, asyncio.Task[None]] = {}
        self._boards: dict[Path, _BoardPort] = {}
        self._scan_task: asyncio.Task[None] | None = None
        self._deadline = math.inf

    # --- API for the daemon ---

    def start(self) -> None:
        if self._scan_task is None and not self.closing:
            self._scan_task = asyncio.create_task(self._scan_loop())

    async def close(self) -> None:
        """Stop: snapshot without content and `end(4001)` at once, ports closed within the
        budget.
        """
        if self.closing:
            return
        self.closing = True
        loop = asyncio.get_running_loop()
        self._deadline = loop.time() + server.STOP_MAX_S
        if self._scan_task is not None:
            self._scan_task.cancel()
        await self._end_ports(self._scan_task)

    @contextlib.asynccontextmanager
    async def port_released(self) -> AsyncIterator[None]:
        """The board's port for another program (esptool): on enter no new probe starts, every
        open port ends its sessions as on `close` and is closed within `server.STOP_MAX_S`, and
        enter returns once no port task is left; on exit scanning resumes at the next scan.

        `health` says `searching` meanwhile. Entering again while released raises `RuntimeError`.
        """
        if self.released:
            raise RuntimeError("the board's port is already released")
        self.released = True
        try:
            loop = asyncio.get_running_loop()
            if not self.closing:
                self._deadline = loop.time() + server.STOP_MAX_S
            await self._end_ports(None)
            yield
        finally:
            self.released = False
            if not self.closing:
                self._deadline = math.inf
                # A fresh start: the board comes back from the flash as a new device.
                self._probes.clear()

    async def _end_ports(self, scan_task: asyncio.Task[None] | None) -> None:
        """Ends every port task (and `scan_task`) by `_deadline`: a session gets the snapshot
        without content and `end(4001)`, a port still being opened is cancelled."""
        for path, task in self._tasks.items():
            board = self._boards.get(path)
            if board is None:
                task.cancel()  # still being opened: `SerialPorts.open` closes the descriptor itself
                continue
            if board.session is not None:
                board.session.stop()
            board.finish(_Outcome.CLOSING)
        tasks = [task for task in (scan_task, *self._tasks.values()) if task is not None]
        if not tasks:
            return
        loop = asyncio.get_running_loop()
        _, pending = await asyncio.wait(tasks, timeout=max(0.0, self._deadline - loop.time()))
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def health(self) -> DisplayUsbHealth:
        if self.released:
            return DisplayUsbHealth(state="searching")
        board = self.owner
        if board is not None and board.session is not None:
            return DisplayUsbHealth(
                state="connected",
                port=board.name,
                firmware=board.firmware,
                since=board.since,
                problem=self.problem,
            )
        port = None
        if self.problem == "permission" and self._permission_port is not None:
            port = str(self._permission_port.path)
        return DisplayUsbHealth(state="searching", port=port, problem=self.problem)

    # --- events from ports ---

    def session_started(self, board: _BoardPort) -> None:
        self.owner = board
        if self.problem == "version":
            self.problem = None
        self._probes.pop(board.candidate.device_key, None)
        log.info("usb_display_connected", port=board.name, firmware=board.firmware)

    def session_gone(self, board: _BoardPort) -> None:
        if self.owner is board:
            self.owner = None
            # Disconnecting the active board resets the counters of the remaining ports.
            self._probes.clear()

    # --- scanning ---

    async def _scan_loop(self) -> None:
        while True:
            try:
                if not self.released:
                    self._scan_once()
            except Exception as exc:
                log.error("usb_display_scan_failed", error=type(exc).__name__)
            await asyncio.sleep(self.timing.scan_interval_s)

    def _scan_once(self) -> None:
        candidates = self.serial.candidates()
        keys = {candidate.device_key for candidate in candidates}
        for key in [key for key in self._probes if key not in keys]:
            del self._probes[key]
        for key in [key for key in self._open_errors if key not in keys]:
            del self._open_errors[key]
        if self._permission_port is not None and self._permission_port.device_key not in keys:
            self._clear_permission()  # a device without access disappeared
        now = asyncio.get_running_loop().time()
        for candidate in candidates:
            if candidate.path in self._tasks:
                continue
            state = self._probes.get(candidate.device_key)
            if state is not None and now < state.next_at:
                continue
            self._tasks[candidate.path] = asyncio.create_task(self._probe(candidate))

    async def _probe(self, candidate: PortCandidate) -> None:
        try:
            await self._probe_port(candidate)
        finally:
            self._tasks.pop(candidate.path, None)

    async def _probe_port(self, candidate: PortCandidate) -> None:
        name = str(candidate.path)
        key = candidate.device_key
        try:
            port = await self.serial.open(candidate.path)
        except PortError as exc:
            # `permission`, `busy`, `gone`: the device was not opened in the kernel, next attempt at
            # the next scan. `io` happens after the kernel open (DTR and RTS toggled), so it counts
            # toward retries like an attempt without a handshake.
            if exc.kind == "permission":
                self.problem = "permission"
                self._permission_port = candidate
            elif exc.kind == "io":
                self._failed(key)
            if self._open_errors.get(key) != exc.kind:
                self._open_errors[key] = exc.kind
                log.warning("usb_display_port_error", port=name, kind=exc.kind)
            return
        self._open_errors.pop(key, None)
        self._clear_permission()
        if self.closing or self.released:
            await port.aclose(0.0)
            return
        log.info("usb_display_probe", port=name)
        board = _BoardPort(self, candidate, port)
        self._boards[candidate.path] = board
        try:
            outcome = await board.run()
            await self._close_port(port, outcome)
        except BaseException:
            port.close()
            raise
        finally:
            del self._boards[candidate.path]
        self._after(board, outcome)

    def _clear_permission(self) -> None:
        if self.problem == "permission":
            self.problem = None
        self._permission_port = None

    async def _close_port(self, port: SerialPortHandle, outcome: _Outcome) -> None:
        if outcome is _Outcome.PORT_ERROR:
            port.close()  # error or disconnect: no waiting
        elif outcome is _Outcome.STALLED:
            await port.aclose(0.0)  # discards unsent frames
        elif outcome is _Outcome.CLOSING:
            remaining = self._deadline - asyncio.get_running_loop().time()
            await port.aclose(max(0.0, min(self.timing.close_flush_s, remaining)))
        else:
            await port.aclose(self.timing.close_flush_s)  # refusal goes out before closing

    def _after(self, board: _BoardPort, outcome: _Outcome) -> None:
        if outcome is _Outcome.PORT_ERROR:
            kind = board.error.kind if board.error is not None else "io"
            log.warning("usb_display_port_error", port=board.name, kind=kind)
            if not board.verified:
                self._failed(board.candidate.device_key)
        elif outcome in _HANDSHAKE_FAILURES:
            log.warning("usb_display_handshake_failed", port=board.name, reason=outcome.value)
            self._failed(board.candidate.device_key)

    def _failed(self, key: str) -> None:
        """Attempt without a handshake: the next one after `probe_retry_s`, after the last one
        the port is ignored.
        """
        state = self._probes.setdefault(key, _ProbeState())
        state.failures += 1
        delays = self.timing.probe_retry_s
        now = asyncio.get_running_loop().time()
        state.next_at = (
            now + delays[state.failures - 1] if state.failures <= len(delays) else math.inf
        )
