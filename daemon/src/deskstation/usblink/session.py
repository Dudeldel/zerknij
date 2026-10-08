"""Jedna sesja z płytką ekranu po uzgodnieniu: klient protokołu, puls, okładka, strażnik zapisu.

Sesja żyje na otwartym porcie płytki (`link._BoardPort`), który czyta port i przekazuje jej
ramki. Klient protokołu to zwykły `ClientConnection` z `ClientHub.serve`, więc bramka
prywatności jest ta sama co dla WebSocketu.

Koniec sesji to `UsbTransport.end`: synchronicznie zamyka transport, dopisuje `end(code)` do
bufora i budzi `run`, który anuluje zadania sesji i czeka na wysłanie `end` najwyżej
`close_flush_s`.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import structlog

from deskstation.api.clients import ClientHub
from deskstation.api.media_art import ArtError, MediaArt
from deskstation.api.protocol import SnapshotMsg
from deskstation.usblink.frames import (
    ArtReply,
    FrameType,
    HelloReply,
    HelloStatus,
    Ping,
    encode_frame,
)
from deskstation.usblink.port import PortError
from deskstation.usblink.transport import (
    CODE_BAD_FRAMES,
    CODE_DEAD,
    CODE_INTERNAL,
    Mailbox,
    OutBuffer,
    UsbTransport,
)

log = structlog.get_logger(__name__)

# Prośby o okładkę czekające w daemonie (ESP wysyła najwyżej 4 naraz); dalej czytnik czeka.
ART_QUEUE_MAX = 8
_ART_STATUSES = frozenset({404, 502})


@dataclass(frozen=True)
class UsbTiming:
    """Czasy łącza (kontrakt łącza, tabela „Czasy i liczniki”); w testach skrócone."""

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
    """Sesja na porcie po `hello_reply(ok)`.

    `on_end(session, code, reason)` dostaje koniec sesji synchronicznie (raz),
    `on_port_error` błąd portu. `board_done` to przyszłość końca portu: przerywa czekanie na
    wysłanie `end`, bo port i tak się zamyka.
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

    # --- wejście od czytnika portu ---

    async def deliver_text(self, payload: bytes) -> None:
        try:
            item: str | bytes = payload.decode("utf-8")
        except UnicodeDecodeError:
            item = payload  # ClientConnection odpowie `bad_message`
        await self.transport.deliver(item)

    async def request_art(self, seq: int) -> None:
        await self._art_requests.put(seq)

    def on_pong(self, seq: int) -> None:
        if seq == self._ping_seq:
            self._pong.set()

    def on_bad_frame(self) -> None:
        """Zepsuta ramka po uzgodnieniu: `bad_frames_max` w oknie kończy sesję kodem 1002."""
        now = time.monotonic()
        self._bad_frames.append(now)
        while self._bad_frames and now - self._bad_frames[0] > self._timing.bad_frames_window_s:
            self._bad_frames.popleft()
        if len(self._bad_frames) >= self._timing.bad_frames_max:
            self.transport.end(CODE_BAD_FRAMES, "bad_frames")

    def reply_hello(self, attempt: int) -> None:
        """Ponowne `hello_reply(ok)` na zdublowane powitanie (sesja bez zmian)."""
        try:
            self.transport.write(
                encode_frame(FrameType.HELLO_REPLY, HelloReply(HelloStatus.OK, attempt).pack())
            )
        except ConnectionError:
            pass

    def stop(self) -> None:
        """Zatrzymanie daemona: ostatni snapshot bez treści i `end(4001)` (bez czekania)."""
        self.transport.stop(self._redacted_snapshot)

    def _redacted_snapshot(self) -> str:
        return SnapshotMsg(topics=self._hub.projected(None, active=False)).model_dump_json()

    def _ended(self, code: int | None, reason: str) -> None:
        self._art_requests.close()
        self._on_end(self, code, reason)

    # --- przebieg ---

    async def run(self) -> bool:
        """Do końca sesji; wynik: czy `end` zdążył wyjść (False: płytka nie odbiera)."""
        tasks = [
            asyncio.create_task(self._serve()),
            asyncio.create_task(self._pulse()),
            asyncio.create_task(self._art_worker()),
            asyncio.create_task(self._watch_writes()),
        ]
        try:
            # `wait`, nie `await`: anulowanie `run` nie może anulować przyszłości transportu.
            await asyncio.wait((self.transport.ended,))
        finally:
            self.transport.end(None, "cancelled")  # nic nie robi po zwykłym końcu
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return await self._flush()

    async def _serve(self) -> None:
        try:
            await self._hub.serve(self.transport)
        except Exception as exc:
            # Bez treści wyjątku (może nieść dane tematu).
            log.error("usb_display_serve_failed", error=type(exc).__name__)
        # `serve` wraca dopiero po zamknięciu transportu; inaczej to błąd wewnętrzny.
        self.transport.end(CODE_INTERNAL, "internal")

    async def _pulse(self) -> None:
        """`ping` co `ping_interval_s`, następny dopiero po pongu poprzedniego.

        Czas na pong liczy się od chwili, gdy bajty pingu trafiły do jądra: ping za dużą
        ramką okładki czeka w buforze, a brak postępu zapisu łapie `_watch_writes`.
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
        """Brak postępu zapisu przez `write_stall_s` przy niepustym buforze: kod 1006."""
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
        """Okładka po kolei (kontrakt łącza, „Okładka”); stan sesji w chwili wpisu do bufora."""
        if not self._hub.active():
            self._reply_art(seq, 423)
            return
        try:
            data, content_type = await self._art.get()
            payload = ArtReply(seq, 200, content_type, data).pack()
        except ArtError as error:
            self._reply_art(seq, error.status if error.status in _ART_STATUSES else 502)
            return
        except Exception as exc:  # ValueError z `pack` albo nieprzewidziany błąd źródła
            log.warning("usb_display_art_failed", error=type(exc).__name__)
            self._reply_art(seq, 502)
            return
        # Kodowanie poza pętlą zdarzeń; ramka nie zależy od stanu sesji, decyzja niżej.
        frame = await asyncio.to_thread(encode_frame, FrameType.ART_REPLY, payload)
        port = self._out.port
        try:
            while port.pending > 0:  # okładka tylko do pustego bufora
                await port.drain_below(1)
        except PortError as exc:
            self.transport.fail(exc)
            raise ConnectionResetError("błąd portu USB") from None
        # Bez `await` od tego miejsca do wpisu: stan sesji z chwili zapisu (fail-closed).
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
        """Odpowiedź bez obrazu; poza `active` zawsze 423 (sprawdzane w chwili zapisu)."""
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
            waiter.exception()  # błąd portu obsłuży czytnik; tu tylko odebrany
            return True
        return self._board_done.done()
