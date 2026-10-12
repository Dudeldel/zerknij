"""Port szeregowy płytki ekranu: tryb surowy termios i I/O przez pętlę asyncio, bez wątków.

DTR i RTS nie są tu nigdy zmieniane: jądro (cdc_acm) podnosi oba jednym żądaniem przy otwarciu
i opuszcza oba przy zamknięciu (`HUPCL`), dlatego ESP32-S3 (USB-Serial-JTAG) się nie resetuje.
Ustawianie linii pojedynczo (`TIOCMBIS`, `TIOCMBIC`, `TIOCMSET`) mogłoby wejść w sekwencję
resetu, więc tych wywołań nie ma.

`write` wpisuje bajty do bufora od razu, bez `await`; wysyła je pisarz pętli. Na tym opiera się
bramka prywatności sesji USB: ramka trafia do bufora pod tą samą blokadą, pod którą powstała.

Odczyt i zapis idą przez `loop.add_reader` i `add_writer`, bez wątków. W wątku (`asyncio.to_thread`)
są tylko wywołania, które na cdc_acm wysyłają synchroniczne komunikaty sterujące USB i przy
zawieszonej płytce mogą czekać do 5 s: otwarcie z `tcsetattr` (SET_LINE_CODING) i końcowe
`os.close` w `aclose` (HUPCL: SET_CONTROL_LINE_STATE).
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
# Błędy odczytu i zapisu, po których urządzenia już nie ma (odłączenie, rozłączenie).
_GONE_ERRNOS = frozenset({errno.EIO, errno.ENODEV, errno.ENXIO, errno.ENOENT})


class PortError(Exception):
    """Błąd portu z rodzajem i (opcjonalnie) nazwą kodu `errno`; komunikat tylko ze stałych."""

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
    """Otwiera port i ustawia tryb surowy (blokujące: wołane w wątku)."""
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
    """Otwarty port szeregowy. Tworzony przez `SerialPort.open`, zamykany przez `aclose`/`close`."""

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
        """Otwiera port w trybie surowym z `CLOCAL` i `HUPCL`; DTR i RTS ustawia jądro.

        `os.open` i termios idą w wątku (komunikaty sterujące USB). Błędy: `permission`
        (EACCES, EPERM), `busy` (EBUSY, np. port w trybie wyłącznym), `gone` (brak pliku albo
        urządzenia), `io` (reszta, także plik, który nie jest terminalem). Anulowanie w trakcie
        otwierania zamyka deskryptor, gdy wątek skończy.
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
        """Bajty w buforze daemona, jeszcze nieoddane do jądra."""
        return self._pending

    @property
    def written(self) -> int:
        """Bajty oddane jądru od otwarcia portu."""
        return self._written

    @property
    def end_mark(self) -> int:
        """Pozycja końca bufora w strumieniu: `written + pending`.

        Odczytana tuż po `write` wskazuje koniec zapisanych bajtów; `wait_written(end_mark)`
        czeka, aż wszystkie trafią do jądra.
        """
        return self._written + self._pending

    # --- odczyt ---

    async def read(self) -> bytes:
        """Czeka na dane i zwraca to, co jest dostępne (niepusty wynik).

        EOF albo EIO (odłączona płytka) daje `PortError("gone")`. Naraz czyta jeden wywołujący.
        Czytnik pętli tylko budzi `read`; bajty czyta sam `read` po przebudzeniu, więc
        anulowanie nigdy ich nie gubi.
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
        """Bajty z deskryptora albo `None`, gdy nic nie czeka; błędy jako `PortError`."""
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

    # --- zapis ---

    def write(self, data: bytes) -> None:
        """Wpisuje bajty do bufora od razu i synchronicznie; wysyła je pisarz pętli.

        Port zamknięty, zamykany (`aclose`) albo po błędzie daje `PortError`. Pusty bufor
        uzupełniony zapisem ustawia `last_progress` na teraz, żeby czas bez postępu liczył się
        od tej chwili.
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
                # Fragmenty w buforze są niepuste, więc `os.write` na deskryptorze
                # nieblokującym zwraca liczbę > 0 albo rzuca `BlockingIOError`; wyniku 0
                # nie ma, a z nim pętli pisarza bez postępu.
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
        """Czeka, aż w buforze będzie mniej niż `limit` bajtów (`drain_below(1)`: pusty bufor).

        Błąd portu albo zamknięcie przerywa czekanie z `PortError`.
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
        """Czeka, aż jądro dostanie bajty do pozycji `mark` w strumieniu (`end_mark`).

        Błąd portu albo zamknięcie przerywa czekanie z `PortError`.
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

    # --- tryb wyłączny i zamknięcie ---

    def set_exclusive(self) -> None:
        """`TIOCEXCL`: kolejne otwarcie portu przez inny program daje `EBUSY`."""
        self._check_usable()
        try:
            fcntl.ioctl(self._fd, termios.TIOCEXCL)
        except OSError as exc:
            raise _io_error(exc.errno) from None
        self._exclusive = True

    async def aclose(self, timeout: float) -> None:  # noqa: ASYNC109 (limit z kontraktu D4)
        """Zamyka port po wysłaniu tego, co już zapisano, najdłużej `timeout` sekund.

        Kolejno: `drain_below(1)` (bufor daemona do jądra), potem czekanie co ok. 10 ms, aż
        kolejka wyjściowa jądra (`TIOCOUTQ`, na cdc_acm URB w locie) będzie pusta. Kolejka,
        która dalej stoi po limicie (płytka nie odbiera), jest porzucana (`TCOFLUSH`), żeby
        zamknięcie w jądrze nie czekało do `closing_wait` (30 s dla cdc_acm). Końcowe
        `os.close` idzie w wątku. Od początku `aclose` `write` daje `PortError`. Błąd portu
        przerywa czekanie i zamyka port od razu. Idempotentne.
        """
        if self._closed or self._closing:
            return
        self._closing = True
        try:
            async with asyncio.timeout(timeout):
                await self.drain_below(1)
                # Jądro nie daje zdarzenia opróżnienia kolejki, więc odpytywanie.
                while self._kernel_out_queue() > 0:  # noqa: ASYNC110
                    await asyncio.sleep(self._KERNEL_QUEUE_POLL_S)
        except (TimeoutError, PortError):
            pass
        if self._closed:
            return
        fd = self._shutdown()
        await asyncio.to_thread(_close_quietly, fd)

    def close(self) -> None:
        """Zamyka port od razu (idempotentne): ścieżka błędu i odłączenia.

        Zdejmuje czytnik i pisarza, porzuca bufor daemona i niewysłaną kolejkę jądra.
        Czekający na `read` i `drain_below` dostają `PortError("io", "closed")`.

        Ryzyko: `os.close` jest tu synchroniczne. Na cdc_acm z `HUPCL` jądro wysyła przy nim
        komunikat sterujący USB (opuszczenie DTR i RTS), który przy zawieszonej, ale wciąż
        wpiętej płytce może zablokować pętlę do 5 s. Przy odłączonym urządzeniu wraca od razu.
        Zwykłe zamknięcie to `aclose`.
        """
        if self._closed:
            return
        self._closing = True
        _close_quietly(self._shutdown())

    def _shutdown(self) -> int:
        """Wszystko z zamknięcia poza samym `os.close`; zwraca deskryptor do zamknięcia."""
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
        """Bajty w kolejce wyjściowej jądra (`TIOCOUTQ`).

        Pseudo-terminal zawsze zgłasza 0 (bajty od razu lądują w buforze wejściowym drugiej
        strony), więc w testach na pseudo-terminalach nic nie jest porzucane przy zamknięciu.
        """
        try:
            raw = fcntl.ioctl(self._fd, termios.TIOCOUTQ, struct.pack("i", 0))
        except OSError:
            return 0
        return int(struct.unpack("i", raw)[0])

    # --- stan ---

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
        """Pierwszy błąd I/O: port bezużyteczny do zamknięcia, czekający dostają błąd."""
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
    """Po anulowanym `open`: zamyka deskryptor, jeśli wątek zdążył go otworzyć."""
    if opening.cancelled() or opening.exception() is not None:
        return
    _close_quietly(opening.result())
