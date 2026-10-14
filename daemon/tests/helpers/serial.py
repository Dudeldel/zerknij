"""USB link stand-ins: a pseudo-terminal pair instead of the board and a sysfs tree in `tmp_path`.

The "board" side is the slave of the pseudo-terminal (path from `os.ttyname`, opened by
`LinuxSerialPorts`), and the test side is the master (non-blocking descriptor). The test writes
and reads on the master side just as the board would on the other end of the cable.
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
    """Pseudo-terminal pair: `path` for `LinuxSerialPorts.open`, `fd` for the test."""

    path: Path
    fd: int
    _slave_fd: int = field(repr=False)
    _test_side_open: bool = field(default=True, repr=False)

    def write(self, data: bytes) -> None:
        """Writes all bytes on the test side (waits when the pseudo-terminal buffer is full)."""
        view = memoryview(data)
        while view:
            try:
                written = os.write(self.fd, view)
            except BlockingIOError:
                _wait_fd(self.fd, write=True)
                continue
            view = view[written:]

    def read_now(self, limit: int = _READ_CHUNK) -> bytes:
        """Bytes available right away on the test side (empty result when nothing is waiting)."""
        try:
            return os.read(self.fd, limit)
        except BlockingIOError:
            return b""

    async def read_some(self, limit: int = _READ_CHUNK, timeout: float = 2.0) -> bytes:
        """Waits for at least one byte on the test side."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            data = self.read_now(limit)
            if data:
                return data
            if loop.time() > deadline:
                raise AssertionError(f"No bytes from the port within {timeout} s")
            await asyncio.sleep(0.002)

    async def read_exactly(self, size: int, timeout: float = 5.0) -> bytes:
        """Reads exactly `size` bytes on the test side."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        out = bytearray()
        while len(out) < size:
            remaining = max(0.0, deadline - loop.time())
            out += await self.read_some(min(_READ_CHUNK, size - len(out)), timeout=remaining)
        return bytes(out)

    def close_test_side(self) -> None:
        """Closes the test side: for the port it looks like an unplugged board."""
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
    """Creates a pseudo-terminal pair; the board side is in raw mode right away."""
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
    """sysfs tree and `/dev` directory in the test directory, laid out like in the Linux kernel.

    `sys/class/tty/ttyACMn` is a symlink to the `tty/ttyACMn` directory of the USB interface,
    and in it `device` points at the interface directory. Above the interface sits the USB
    device directory with the files `idVendor`, `idProduct`, `busnum` and `devnum`.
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
        """Adds a USB device with port `name`; returns the USB device directory.

        `target` is the path that `dev_root/name` points to (e.g. the board side of a
        pseudo-terminal pair). `missing` omits selected device files (`idVendor`, `idProduct`,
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
        """A new plug-in of the same device: the kernel assigns a new `devnum`."""
        (self.usb_dir(usb_path, busnum) / "devnum").write_text(f"{devnum}\n", encoding="ascii")

    def add_broken_link(self, name: str) -> None:
        """A `class/tty/name` entry pointing at a nonexistent directory."""
        (self.sysfs_root / "class" / "tty" / name).symlink_to(self.sysfs_root / "missing" / name)

    def remove(self, name: str) -> None:
        """Removes the port entry from `class/tty` (the device disappeared)."""
        (self.sysfs_root / "class" / "tty" / name).unlink()
