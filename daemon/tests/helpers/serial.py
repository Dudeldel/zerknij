"""Atrapy łącza USB: para pseudo-terminali zamiast płytki i drzewo sysfs w `tmp_path`.

Strona „płytki” to slave pseudo-terminala (ścieżka z `os.ttyname`, otwiera ją `SerialPort`),
a strona testu to master (deskryptor nieblokujący). Test pisze i czyta po stronie mastera tak,
jak robiłaby to płytka po drugiej stronie kabla.
"""

from __future__ import annotations

import asyncio
import os
import select
import termios
import tty
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

_READ_CHUNK = 64 * 1024


@dataclass
class PtyPair:
    """Para pseudo-terminali: `path` dla `SerialPort.open`, `fd` dla testu."""

    path: Path
    fd: int
    _slave_fd: int = field(repr=False)
    _test_side_open: bool = field(default=True, repr=False)

    def write(self, data: bytes) -> None:
        """Wpisuje wszystkie bajty po stronie testu (czeka, gdy bufor pseudo-terminala jest pełny)."""
        view = memoryview(data)
        while view:
            try:
                written = os.write(self.fd, view)
            except BlockingIOError:
                _wait_fd(self.fd, write=True)
                continue
            view = view[written:]

    def read_now(self, limit: int = _READ_CHUNK) -> bytes:
        """Bajty dostępne od razu po stronie testu (pusty wynik, gdy nic nie czeka)."""
        try:
            return os.read(self.fd, limit)
        except BlockingIOError:
            return b""

    async def read_some(self, limit: int = _READ_CHUNK, timeout: float = 2.0) -> bytes:
        """Czeka na co najmniej jeden bajt po stronie testu."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            data = self.read_now(limit)
            if data:
                return data
            if loop.time() > deadline:
                raise AssertionError(f"Brak bajtów od portu w ciągu {timeout} s")
            await asyncio.sleep(0.002)

    async def read_exactly(self, size: int, timeout: float = 5.0) -> bytes:
        """Czyta dokładnie `size` bajtów po stronie testu."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        out = bytearray()
        while len(out) < size:
            remaining = max(0.0, deadline - loop.time())
            out += await self.read_some(min(_READ_CHUNK, size - len(out)), timeout=remaining)
        return bytes(out)

    def close_test_side(self) -> None:
        """Zamyka stronę testu: dla portu wygląda to jak odłączona płytka."""
        if self._test_side_open:
            self._test_side_open = False
            os.close(self.fd)

    def close(self) -> None:
        self.close_test_side()
        with suppress(OSError):
            os.close(self._slave_fd)


def _wait_fd(fd: int, *, write: bool) -> None:
    poller = select.poll()
    poller.register(fd, select.POLLOUT if write else select.POLLIN)
    poller.poll(1000)


def make_pty_pair() -> PtyPair:
    """Tworzy parę pseudo-terminali; strona płytki jest od razu w trybie surowym."""
    master, slave = os.openpty()
    attrs = termios.tcgetattr(slave)
    tty.cfmakeraw(attrs)
    termios.tcsetattr(slave, termios.TCSANOW, attrs)
    os.set_blocking(master, False)
    return PtyPair(path=Path(os.ttyname(slave)), fd=master, _slave_fd=slave)


@contextmanager
def pty_pair() -> Iterator[PtyPair]:
    pair = make_pty_pair()
    try:
        yield pair
    finally:
        pair.close()


class FakeSysfs:
    """Drzewo sysfs i katalog `/dev` w katalogu testu, układem jak w jądrze Linuksa.

    `sys/class/tty/ttyACMn` to dowiązanie do katalogu `tty/ttyACMn` interfejsu USB, a w nim
    `device` wskazuje katalog interfejsu. Nad interfejsem leży katalog urządzenia USB z plikami
    `idVendor`, `idProduct`, `busnum` i `devnum`.
    """

    def __init__(self, root: Path) -> None:
        self.sysfs_root = root / "sys"
        self.dev_root = root / "dev"
        (self.sysfs_root / "class" / "tty").mkdir(parents=True, exist_ok=True)
        self.dev_root.mkdir(parents=True, exist_ok=True)

    def usb_dir(self, usb_path: str, busnum: int = 1) -> Path:
        return (
            self.sysfs_root / "devices" / "pci0000:00" / "0000:00:14.0" / f"usb{busnum}" / usb_path
        )

    def add_device(
        self,
        name: str = "ttyACM0",
        *,
        vid: str = "303a",
        pid: str = "1001",
        busnum: int = 1,
        devnum: int = 2,
        usb_path: str = "1-2",
        target: Path | None = None,
        missing: tuple[str, ...] = (),
    ) -> Path:
        """Dodaje urządzenie USB z portem `name`; zwraca katalog urządzenia USB.

        `target` to ścieżka, na którą wskazuje `dev_root/name` (np. strona płytki pary
        pseudo-terminali). `missing` pomija wybrane pliki urządzenia (`idVendor`, `idProduct`,
        `busnum`, `devnum`).
        """
        usb = self.usb_dir(usb_path, busnum)
        iface = usb / f"{usb_path}:1.0"
        tty_dir = iface / "tty" / name
        tty_dir.mkdir(parents=True, exist_ok=True)
        values = {
            "idVendor": vid,
            "idProduct": pid,
            "busnum": str(busnum),
            "devnum": str(devnum),
        }
        for file_name, value in values.items():
            if file_name not in missing:
                (usb / file_name).write_text(f"{value}\n", encoding="ascii")
        device_link = tty_dir / "device"
        if not device_link.is_symlink():
            device_link.symlink_to(Path("..") / "..")
        class_link = self.sysfs_root / "class" / "tty" / name
        if not class_link.is_symlink():
            class_link.symlink_to(os.path.relpath(tty_dir, class_link.parent))
        if target is not None:
            dev_link = self.dev_root / name
            if dev_link.is_symlink():
                dev_link.unlink()
            dev_link.symlink_to(target)
        return usb

    def set_devnum(self, usb_path: str, devnum: int, busnum: int = 1) -> None:
        """Nowe wpięcie tego samego urządzenia: jądro nadaje nowy `devnum`."""
        (self.usb_dir(usb_path, busnum) / "devnum").write_text(f"{devnum}\n", encoding="ascii")

    def add_broken_link(self, name: str) -> None:
        """Wpis `class/tty/name` wskazujący nieistniejący katalog."""
        (self.sysfs_root / "class" / "tty" / name).symlink_to(self.sysfs_root / "missing" / name)

    def remove(self, name: str) -> None:
        """Usuwa wpis portu z `class/tty` (urządzenie zniknęło)."""
        (self.sysfs_root / "class" / "tty" / name).unlink()
