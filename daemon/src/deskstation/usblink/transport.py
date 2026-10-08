"""Transport klienta po USB: jedna sesja z płytką ekranu (`ClientTransport` z `api/transport.py`).

Kontrakt fail-closed jak w WebSocket: `send_text` koduje ramkę i wpisuje ją do bufora portu
(`SerialPort.write`, synchronicznie), zanim pierwszy raz odda sterowanie pętli. Czeka dopiero
potem, aż w buforze zostanie mniej niż `SEND_WAIT_BELOW` bajtów (bez ramki okładki).

Koniec sesji (`UsbTransport.end`) jest synchroniczny: transport od razu jest zamknięty
(`ClientConnection.send` nic już nie wyśle), ramka `end` trafia do bufora portu bez blokady
wysyłki, a czekanie w `send_text` przerywa `ConnectionError`. Dzięki temu płytka, która nie
odbiera, nie wstrzyma końca sesji ani zatrzymania daemona (uwaga D2a: `ClientConnection.send`
trzyma blokadę wysyłki w czasie czekania na bufor).
"""

from __future__ import annotations

import asyncio
import re
from collections import deque
from collections.abc import AsyncIterator, Callable

import structlog

from deskstation.usblink.frames import MAX_TEXT_BYTES, End, FrameType, encode_frame
from deskstation.usblink.port import PortError, SerialPort

log = structlog.get_logger(__name__)

# Bufor wyjściowy daemona (kontrakt łącza): bez ramki okładki w trakcie wysyłki.
OUT_BUFFER_MAX = 512 * 1024
# `send_text` wraca, gdy w buforze (bez okładki) zostało mniej bajtów.
SEND_WAIT_BELOW = 256 * 1024
# Wiadomości od płytki czekające na `ClientConnection` (dalej czytnik portu czeka).
INCOMING_MAX = 32

# Kody `end` (kontrakt łącza) i powody w logach.
CODE_STOP = 4001
CODE_INTERNAL = 1011
CODE_DEAD = 1006
CODE_BAD_FRAMES = 1002
CODE_OVERFLOW = 1009
_CLOSE_REASONS = {CODE_STOP: "stop", CODE_INTERNAL: "internal"}

# Komunikaty wyjątków tylko ze stałych (trafiają do logu `client_connection_error`).
_CLOSED = "sesja USB zakończona"
_PORT_FAILED = "błąd portu USB"

_MESSAGE_TYPE = re.compile(rb'"type"\s*:\s*"([a-z_]{1,32})"')


class BufferFull(Exception):
    """Bufor wyjściowy (bez okładki i ramki tekstu w trakcie wysyłki) ma już `OUT_BUFFER_MAX` B."""


class OutBuffer:
    """Bufor wyjściowy portu z limitem; ramka okładki leży poza limitem.

    Okładka trafia do bufora tylko wtedy, gdy jest pusty, więc zawsze stoi na początku
    kolejki. Bajty okładki jeszcze niewysłane to `art_end - port.written`.

    Limit: zapis odrzucony (`BufferFull`), gdy w buforze czeka już `OUT_BUFFER_MAX` bajtów
    poza okładką i poza ramką tekstu, na której wysłanie właśnie czeka `send_text`
    (`write(..., text=True)` do `release_text`). Tak liczony bufor przy zwykłym ruchu ma
    najwyżej `SEND_WAIT_BELOW` (reszta poprzedniego tekstu, po której `send_text` wrócił) plus
    drobne ramki sterujące, więc ping, odpowiedź o okładkę ani powitanie za największą
    wiadomością nie dają fałszywego 1009. Limit osiąga płytka, która zasypuje daemona
    prośbami (okładka, powitania) i nie odbiera odpowiedzi.
    """

    def __init__(self, port: SerialPort) -> None:
        self.port = port
        self._art_end = 0
        # Ramka tekstu w trakcie `send_text`: pozycje początku i końca w strumieniu portu.
        self._text_start = 0
        self._text_end = 0

    def _art_unsent(self) -> int:
        return max(0, self._art_end - self.port.written)

    def _text_unsent(self) -> int:
        return max(0, self._text_end - max(self.port.written, self._text_start))

    def queued(self) -> int:
        """Bajty w buforze poza ramką okładki."""
        return self.port.pending - self._art_unsent()

    def write(self, frame: bytes, *, text: bool = False) -> int:
        """Ramka z limitem bufora; zwraca pozycję jej końca (`SerialPort.end_mark`).

        `text=True`: ramka `send_text`, poza limitem do `release_text`.
        """
        if self.queued() - self._text_unsent() >= OUT_BUFFER_MAX:
            raise BufferFull
        start = self.port.end_mark
        mark = self.write_unchecked(frame)
        if text:
            self._text_start, self._text_end = start, mark
        return mark

    def release_text(self) -> None:
        """`send_text` wrócił albo przerwał czekanie: reszta ramki znów liczy się do limitu."""
        self._text_start = self._text_end = 0

    def write_unchecked(self, frame: bytes) -> int:
        """Ramka bez limitu (powitania przed sesją, `end`, ostatni snapshot przy zatrzymaniu)."""
        self.port.write(frame)
        return self.port.end_mark

    def write_art(self, frame: bytes) -> int:
        """Ramka okładki, tylko do pustego bufora."""
        if self.port.pending:
            raise RuntimeError("okładka tylko do pustego bufora")
        self._art_end = self.write_unchecked(frame)
        return self._art_end

    def backlog_target(self, mark: int, below: int) -> int | None:
        """Ile bajtów musi przyjąć jądro, żeby do `mark` zostało mniej niż `below` poza okładką.

        `None`: warunek już spełniony. Okładka stoi zawsze przed `mark` (zapisana do pustego
        bufora), więc po osiągnięciu wyniku jest już cała wysłana.
        """
        written = self.port.written
        if mark - written - self._art_unsent() < below:
            return None
        return mark - below + 1


class Mailbox[T]:
    """Kolejka z limitem i zamknięciem: `put` czeka na miejsce, `get` po zamknięciu daje None."""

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
    """Typ wiadomości protokołu do logu (tylko `[a-z_]`, bez treści)."""
    match = _MESSAGE_TYPE.search(raw[:64])
    return match.group(1).decode("ascii") if match else "unknown"


class UsbTransport:
    """`ClientTransport` jednej sesji USB. Tworzy go i prowadzi `UsbSession`.

    `on_end(code, reason)` dostaje koniec sesji (synchronicznie, raz). `on_port_error`
    dostaje błąd portu zauważony przy zapisie albo czekaniu.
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
        self.end_mark: int | None = None  # koniec ramki `end` w strumieniu portu
        self.reason: str | None = None

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def close_code(self) -> int | None:
        return self._close_code

    @property
    def ended(self) -> asyncio.Future[None]:
        """Rozstrzygnięty przy końcu sesji (nigdy anulowany przez czekających)."""
        return self._ended

    # --- ClientTransport ---

    async def send_text(self, data: str) -> None:
        if self._closed:
            raise ConnectionResetError(_CLOSED)
        raw = data.encode("utf-8")
        if len(raw) > MAX_TEXT_BYTES:
            log.warning("usb_display_message_too_large", type=message_type(raw), size=len(raw))
            if not self._active():
                # Wiadomość zbudowana poza `active` mogła ukrywać treść (np. snapshot po
                # blokadzie): bez niej płytka pokazywałaby stary stan, więc koniec sesji.
                # `active` jest tu tym samym odczytem co przy budowie (bez `await` pomiędzy).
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
        # Bez sprzątania z `await` w `finally` (uwaga D2c): koniec przez zamknięcie skrzynki.
        while (item := await self._incoming.get()) is not None:
            yield item

    async def close(self, code: int, message: bytes = b"") -> None:
        self.end(code, _CLOSE_REASONS.get(code, "closed"))

    # --- dla sesji i czytnika portu ---

    async def deliver(self, item: str | bytes) -> None:
        """Wiadomość od płytki dla `ClientConnection`; czeka, gdy skrzynka jest pełna."""
        await self._incoming.put(item)

    def write(self, frame: bytes, *, text: bool = False) -> int:
        """Ramka z limitem bufora (synchronicznie). Każdy błąd jako `ConnectionError`.

        Przepełnienie kończy sesję kodem 1009, błąd portu kończy ją bez `end` (uwaga D2b:
        `ClientHub.serve` łapie tylko `ConnectionError`).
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
        """Błąd portu: sesja kończy się bez ramki `end`."""
        self._on_port_error(exc)
        self.end(None, "port_error")

    def end(self, code: int | None, reason: str) -> None:
        """Koniec sesji (idempotentny, synchroniczny): `end(code)` prosto do bufora portu.

        Bez blokady wysyłki i bez limitu bufora: ramka ląduje za wszystkim, co już czeka.
        `code=None` kończy bez ramki (nowe powitanie, błąd portu).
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
        """Zatrzymanie daemona: ostatni snapshot bez treści i `end(4001)`, bez czekania.

        Gdy `ClientHub.close_all` zdążył zrobić to sam, transport jest już zamknięty i nic się
        nie dzieje. Inaczej (np. `end_session` czeka na blokadę wysyłki trzymaną przez wolną
        płytkę) obie ramki trafiają do bufora od razu, a czekający `send_text` dostaje
        `ConnectionError` i zwalnia blokadę.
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
        """Czeka na wysyłkę do `target`; koniec sesji przerywa czekanie z `ConnectionError`."""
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
