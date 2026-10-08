"""Łącze z płytką ekranu przez USB: wyszukiwanie, uzgodnienie, sesje (plan ekranu ESP, D4).

Kto co robi:
- `UsbDisplayLink` co `scan_interval_s` czyta sysfs (`scan.find_candidates`) i dla każdego
  nowego portu płytki uruchamia zadanie portu: otwarcie, `_BoardPort.run`, zamknięcie,
  ponowienia według `probe_retry_s`.
- `_BoardPort` jest jedynym czytelnikiem portu. Do pierwszego poprawnego `hello_device` nic
  nie pisze (obce urządzenia `303a:1001` nie dostają ani bajtu), potem odpowiada na powitania
  i prowadzi sesje (`UsbSession`). Port zostaje otwarty między sesjami.
- Zatrzymanie (`close`): każda sesja dostaje od razu ostatni snapshot bez treści i `end(4001)`
  (jeśli `ClientHub.close_all` nie zrobił tego pierwszy), potem port zamyka `aclose` z
  limitem; całość mieści się w `server.STOP_MAX_S`.
"""

from __future__ import annotations

import asyncio
import enum
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import structlog

from deskstation.api import server
from deskstation.api.clients import ClientHub
from deskstation.api.media_art import MediaArt
from deskstation.core.clock import Clock, SystemClock
from deskstation.sources.health import DisplayUsbHealth
from deskstation.usblink import frames
from deskstation.usblink.frames import (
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
from deskstation.usblink.port import PortError, SerialPort
from deskstation.usblink.scan import PortCandidate, find_candidates
from deskstation.usblink.session import UsbSession, UsbTiming
from deskstation.usblink.transport import OUT_BUFFER_MAX, OutBuffer

__all__ = ["OUT_BUFFER_MAX", "UsbDisplayLink", "UsbTiming", "safe_firmware"]

log = structlog.get_logger(__name__)

Problem = Literal["permission", "version"]
DEFAULT_TIMING = UsbTiming()


def safe_firmware(value: str | None) -> str | None:
    """Wersja firmware do `health` i logów: ASCII 0x20–0x7E, najwyżej 32 znaki."""
    if value is None:
        return None
    cleaned = "".join(ch for ch in value if 0x20 <= ord(ch) <= 0x7E)[: frames.FIRMWARE_MAX_BYTES]
    return cleaned or None


class _Outcome(enum.Enum):
    TIMEOUT = "timeout"  # brak `hello_device` w `handshake_timeout_s`
    BUSY = "busy"  # inna płytka połączona
    VERSION = "version"  # niezgodna wersja łącza
    PORT_ERROR = "port_error"  # błąd I/O albo odłączenie
    STALLED = "stalled"  # `end` nie wyszedł w `close_flush_s`: płytka nie odbiera
    CLOSING = "closing"  # zatrzymanie daemona


_HANDSHAKE_FAILURES = frozenset({_Outcome.TIMEOUT, _Outcome.BUSY, _Outcome.VERSION})


@dataclass
class _ProbeState:
    failures: int = 0
    next_at: float = 0.0


class _BoardPort:
    """Otwarty port płytki: czytnik, uzgodnienie i sesje."""

    def __init__(self, link: UsbDisplayLink, candidate: PortCandidate, port: SerialPort) -> None:
        self.link = link
        self.candidate = candidate
        self.name = str(candidate.path)
        self.port = port
        self.out = OutBuffer(port)
        self.verified = False  # było `hello_reply(ok)`: port w trybie wyłącznym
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
            self.finish(_Outcome.CLOSING)  # anulowanie `run`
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
            # Bez treści wyjątku (może nieść dane ramki). Port zamykany jak po błędzie I/O
            # (bez `end`): następne wyszukiwanie otworzy go od nowa, zamiast zostawić port
            # w trybie wyłącznym bez czytelnika.
            log.error("usb_display_reader_failed", port=self.name, error=type(exc).__name__)
            self._port_failed(PortError("io", "reader"))

    async def _dispatch(self, item: Frame | FrameError) -> None:
        session = self.session
        if isinstance(item, FrameError):
            # Przed uzgodnieniem i między sesjami zepsute ramki są pomijane bez liczenia.
            if session is not None:
                session.on_bad_frame()
            return
        if item.type == FrameType.HELLO_DEVICE:
            hello = HelloDevice.unpack(item.payload)
            if hello is not None:
                self._on_hello(hello)
            return
        if session is None:
            return  # przed uzgodnieniem liczy się tylko poprawne `hello_device`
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
        # Nieznany typ albo zły układ danych: pominięte, bez liczenia do błędów.

    def _on_hello(self, hello: HelloDevice) -> None:
        """Uzgodnienie (kontrakt łącza, „Uzgodnienie i sesje”, punkty 1 i 2)."""
        link = self.link
        if link.closing:
            return
        session = self.session
        if session is not None:
            if hello.attempt == self.attempt:
                session.reply_hello(hello.attempt)  # zdublowane powitanie z bufora USB
                return
            session.transport.end(None, "new_attempt")  # nowa próba: bez ramki `end`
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
            # `end` nie wyszedł: port zamknięty bez czekania (porzuca stare ramki), następne
            # wyszukiwanie otworzy go od nowa.
            self.finish(_Outcome.STALLED)


class UsbDisplayLink:
    """Wyszukiwanie płytki i sesje USB; zadanie daemona obok serwera API (nie źródło)."""

    def __init__(
        self,
        hub: ClientHub,
        art: MediaArt,
        *,
        timing: UsbTiming = DEFAULT_TIMING,
        sysfs_root: Path | None = None,
        dev_root: Path | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.hub = hub
        self.art = art
        self.timing = timing
        self.clock = clock or SystemClock()
        # None: `scan.SYSFS_ROOT` i `scan.DEV_ROOT` z chwili wywołania (strażnik testów).
        self._sysfs_root = sysfs_root
        self._dev_root = dev_root
        self.owner: _BoardPort | None = None
        self.problem: Problem | None = None
        # Port, którego dotyczy `problem = "permission"` (ścieżka i klucz urządzenia).
        self._permission_port: PortCandidate | None = None
        self.closing = False
        self._probes: dict[str, _ProbeState] = {}
        self._open_errors: dict[str, str] = {}
        self._tasks: dict[Path, asyncio.Task[None]] = {}
        self._boards: dict[Path, _BoardPort] = {}
        self._scan_task: asyncio.Task[None] | None = None
        self._deadline = math.inf

    # --- API dla daemona ---

    def start(self) -> None:
        if self._scan_task is None and not self.closing:
            self._scan_task = asyncio.create_task(self._scan_loop())

    async def close(self) -> None:
        """Zatrzymanie: snapshot bez treści i `end(4001)` od razu, porty zamknięte w budżecie."""
        if self.closing:
            return
        self.closing = True
        loop = asyncio.get_running_loop()
        self._deadline = loop.time() + server.STOP_MAX_S
        if self._scan_task is not None:
            self._scan_task.cancel()
        for path, task in self._tasks.items():
            board = self._boards.get(path)
            if board is None:
                task.cancel()  # jeszcze otwierany: `SerialPort.open` zamknie deskryptor sam
                continue
            if board.session is not None:
                board.session.stop()
            board.finish(_Outcome.CLOSING)
        tasks = [task for task in (self._scan_task, *self._tasks.values()) if task is not None]
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=max(0.0, self._deadline - loop.time()))
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def health(self) -> DisplayUsbHealth:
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

    # --- zdarzenia od portów ---

    def session_started(self, board: _BoardPort) -> None:
        self.owner = board
        if self.problem == "version":
            self.problem = None
        self._probes.pop(board.candidate.device_key, None)
        log.info("usb_display_connected", port=board.name, firmware=board.firmware)

    def session_gone(self, board: _BoardPort) -> None:
        if self.owner is board:
            self.owner = None
            # Rozłączenie aktywnej płytki zeruje liczniki pozostałych portów.
            self._probes.clear()

    # --- wyszukiwanie ---

    async def _scan_loop(self) -> None:
        while True:
            try:
                self._scan_once()
            except Exception as exc:
                log.error("usb_display_scan_failed", error=type(exc).__name__)
            await asyncio.sleep(self.timing.scan_interval_s)

    def _scan_once(self) -> None:
        candidates = find_candidates(self._sysfs_root, self._dev_root)
        keys = {candidate.device_key for candidate in candidates}
        for key in [key for key in self._probes if key not in keys]:
            del self._probes[key]
        for key in [key for key in self._open_errors if key not in keys]:
            del self._open_errors[key]
        if self._permission_port is not None and self._permission_port.device_key not in keys:
            self._clear_permission()  # urządzenie bez dostępu zniknęło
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
            port = await SerialPort.open(candidate.path)
        except PortError as exc:
            # `permission`, `busy`, `gone`: urządzenie nie otwarte w jądrze, kolejna próba przy
            # następnym wyszukiwaniu. `io` zdarza się już po otwarciu w jądrze (DTR i RTS
            # przełączone), więc liczy się do ponowień jak próba bez uzgodnienia.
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
        if self.closing:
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

    async def _close_port(self, port: SerialPort, outcome: _Outcome) -> None:
        if outcome is _Outcome.PORT_ERROR:
            port.close()  # błąd albo odłączenie: bez czekania
        elif outcome is _Outcome.STALLED:
            await port.aclose(0.0)  # porzuca niewysłane ramki
        elif outcome is _Outcome.CLOSING:
            remaining = self._deadline - asyncio.get_running_loop().time()
            await port.aclose(max(0.0, min(self.timing.close_flush_s, remaining)))
        else:
            await port.aclose(self.timing.close_flush_s)  # odmowa wychodzi przed zamknięciem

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
        """Próba bez uzgodnienia: następna po `probe_retry_s`, po ostatniej port ignorowany."""
        state = self._probes.setdefault(key, _ProbeState())
        state.failures += 1
        delays = self.timing.probe_retry_s
        now = asyncio.get_running_loop().time()
        state.next_at = (
            now + delays[state.failures - 1] if state.failures <= len(delays) else math.inf
        )
