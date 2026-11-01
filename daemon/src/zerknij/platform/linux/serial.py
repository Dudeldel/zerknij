"""Linux serial ports of the display board: sysfs scan, termios port, ModemManager check.

Finding the board: names in `/dev/serial/by-id/` carry no VID and PID, so sysfs is the source:
from `class/tty/ttyACMn/device` the USB interface directory, and in the parent directory (the USB
device) `idVendor`, `idProduct`, `busnum` and `devnum`.

The port: raw termios mode and I/O through the asyncio loop, no threads. DTR and RTS are never
changed here: the kernel (cdc_acm) raises both with one request on open and drops both on close
(`HUPCL`), which is why the ESP32-S3 (USB-Serial-JTAG) does not reset. Setting the lines one by
one (`TIOCMBIS`, `TIOCMBIC`, `TIOCMSET`) could trigger the reset sequence, so those calls are
absent.

`write` puts bytes into the buffer immediately, without `await`; the loop's writer sends them.
The privacy gate of the USB session relies on this: a frame lands in the buffer under the same
lock under which it was built.

Reading and writing go through `loop.add_reader` and `add_writer`, without threads. Only the
calls that send synchronous USB control messages on cdc_acm, and may wait up to 5 s with a
hung board, run in a thread (`asyncio.to_thread`): the open with `tcsetattr`
(SET_LINE_CODING) and the final `os.close` in `aclose` (HUPCL: SET_CONTROL_LINE_STATE).
"""

from __future__ import annotations

import sys

assert sys.platform == "linux"

import asyncio
import errno
import fcntl
import os
import re
import shlex
import struct
import subprocess
import termios
import time
import tty
from collections import deque
from collections.abc import Iterable, Sequence
from pathlib import Path

from zerknij.core.checks import Check
from zerknij.platform.serial import AccessRule, PortCandidate, PortError, PortErrorKind

USB_VID = "303a"
USB_PID = "1001"
# ModemManager and udev rules (ESP display plan, D5).
MODEMMANAGER_COMMAND = ("systemctl", "is-active", "ModemManager")
UDEV_RULE_DIRS = (
    Path("/etc/udev/rules.d"),
    Path("/run/udev/rules.d"),
    Path("/usr/lib/udev/rules.d"),
    Path("/lib/udev/rules.d"),
)
# The board's rule (docs/setup.md, "udev rule"): ModemManager ignores the board, and `uaccess`
# gives the logged-in user its port.
UDEV_RULE = (
    'ATTRS{idVendor}=="303a", ATTRS{idProduct}=="1001", '
    'ENV{ID_MM_DEVICE_IGNORE}="1", TAG+="uaccess"'
)
UDEV_RULE_FILE = Path("/etc/udev/rules.d/70-zerknij-esp.rules")
# What a rule line must hold to count, for `doctor` (ModemManager) and for access.
_IGNORE_TOKENS = (USB_VID, "ID_MM_DEVICE_IGNORE")
_ACCESS_TOKENS = (*_IGNORE_TOKENS, "uaccess")
# systemd applies the `uaccess` tag in this file: a tag set by a later file has no effect.
UACCESS_BEFORE = "73-seat-late.rules"
# A hung systemctl must not stop `doctor` from producing a result.
SYSTEMCTL_TIMEOUT_S = 5.0

_PORT_NAME = re.compile(r"ttyACM(\d+)")
_PORT_PATH = re.compile(r"/dev/ttyACM\d+")


def _find_candidates(sysfs: Path, dev: Path) -> list[PortCandidate]:
    """Board ports in `ttyACM` number order; entries with missing files or broken links are
    skipped."""
    try:
        entries = list((sysfs / "class" / "tty").iterdir())
    except OSError:
        return []
    found: list[tuple[int, PortCandidate]] = []
    for entry in entries:
        match = _PORT_NAME.fullmatch(entry.name)
        if match is None:
            continue
        key = _board_key(entry)
        if key is not None:
            found.append((int(match.group(1)), PortCandidate(dev / entry.name, key)))
    found.sort(key=lambda item: item[0])
    return [candidate for _, candidate in found]


def _board_key(tty_entry: Path) -> str | None:
    """Device key when the port belongs to the board, otherwise `None`."""
    try:
        interface = (tty_entry / "device").resolve(strict=True)
        usb_device = interface.parent
        vendor = _read(usb_device / "idVendor").lower()
        product = _read(usb_device / "idProduct").lower()
        if (vendor, product) != (USB_VID, USB_PID):
            return None
        busnum = _read(usb_device / "busnum")
        devnum = _read(usb_device / "devnum")
    except (OSError, RuntimeError, ValueError):
        # RuntimeError: symlink loop in `resolve` (Python 3.12).
        return None
    if not busnum or not devnum:
        return None
    return f"{usb_device}#{busnum}:{devnum}"


def _read(path: Path) -> str:
    return path.read_text(encoding="ascii").strip()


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
# Read and write errors after which the device is gone (unplugged, disconnected).
_GONE_ERRNOS = frozenset({errno.EIO, errno.ENODEV, errno.ENXIO, errno.ENOENT})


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
    """Opens the port and sets raw mode (blocking: called in a thread)."""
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
    """Open serial port. Created by `SerialPort.open`, closed by `aclose`/`close`."""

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
        """Opens the port in raw mode with `CLOCAL` and `HUPCL`; the kernel sets DTR and RTS.

        `os.open` and termios run in a thread (USB control messages). Errors: `permission`
        (EACCES, EPERM), `busy` (EBUSY, e.g. port in exclusive mode), `gone` (no file or device),
        `io` (the rest, including a file that is not a terminal). Cancelling during the open closes
        the descriptor once the thread finishes.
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
        """Bytes in the daemon's buffer, not yet handed to the kernel."""
        return self._pending

    @property
    def written(self) -> int:
        """Bytes handed to the kernel since the port was opened."""
        return self._written

    @property
    def end_mark(self) -> int:
        """Position of the buffer end in the stream: `written + pending`.

        Read right after `write`, it points to the end of the written bytes;
        `wait_written(end_mark)` waits until all of them reach the kernel.
        """
        return self._written + self._pending

    # --- reading ---

    async def read(self) -> bytes:
        """Waits for data and returns what is available (non-empty result).

        EOF or EIO (unplugged board) gives `PortError("gone")`. One caller reads at a time.
        The loop's reader only wakes `read`; `read` itself reads the bytes after waking up, so
        cancellation never loses them.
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
        """Bytes from the descriptor, or `None` when nothing is waiting; errors as `PortError`."""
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

    # --- writing ---

    def write(self, data: bytes) -> None:
        """Puts bytes into the buffer immediately and synchronously; the loop's writer sends them.

        A closed port, one being closed (`aclose`) or one after an error gives `PortError`. An empty
        buffer refilled by a write sets `last_progress` to now, so that the time without progress is
        counted from that moment.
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
                # Chunks in the buffer are non-empty, so `os.write` on a non-blocking
                # descriptor returns a number > 0 or raises `BlockingIOError`; a result of 0
                # does not occur, and neither does a writer loop without progress.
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
        """Waits until the buffer holds fewer than `limit` bytes (`drain_below(1)`: empty buffer).

        A port error or closing interrupts the wait with `PortError`.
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
        """Waits until the kernel has received bytes up to stream position `mark` (`end_mark`).

        A port error or closing interrupts the wait with `PortError`.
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

    # --- exclusive mode and closing ---

    def set_exclusive(self) -> None:
        """`TIOCEXCL`: a subsequent open of the port by another program gives `EBUSY`."""
        self._check_usable()
        try:
            fcntl.ioctl(self._fd, termios.TIOCEXCL)
        except OSError as exc:
            raise _io_error(exc.errno) from None
        self._exclusive = True

    async def aclose(self, timeout: float) -> None:  # noqa: ASYNC109 (limit from contract D4)
        """Closes the port after sending what was already written, at most `timeout` seconds.

        In order: `drain_below(1)` (daemon buffer to kernel), then polling about every 10 ms until
        the kernel's output queue (`TIOCOUTQ`, in-flight URBs on cdc_acm) is empty. A queue that
        is still stuck after the limit (the board is not receiving) is discarded (`TCOFLUSH`), so
        that the close in the kernel does not wait up to `closing_wait` (30 s for cdc_acm). The
        final `os.close` runs in a thread. From the start of `aclose`, `write` gives `PortError`.
        A port error interrupts the wait and closes the port at once. Idempotent.
        """
        if self._closed or self._closing:
            return
        self._closing = True
        try:
            async with asyncio.timeout(timeout):
                await self.drain_below(1)
                # The kernel gives no queue-drained event, hence the polling.
                while self._kernel_out_queue() > 0:  # noqa: ASYNC110
                    await asyncio.sleep(self._KERNEL_QUEUE_POLL_S)
        except (TimeoutError, PortError):
            pass
        if self._closed:
            return
        fd = self._shutdown()
        await asyncio.to_thread(_close_quietly, fd)

    def close(self) -> None:
        """Closes the port at once (idempotent): the error and disconnect path.

        Removes the reader and writer, discards the daemon buffer and the unsent kernel queue.
        Callers waiting in `read` and `drain_below` get `PortError("io", "closed")`.

        Risk: `os.close` is synchronous here. On cdc_acm with `HUPCL` the kernel sends a USB
        control message on it (dropping DTR and RTS), which with a hung but still plugged-in board
        can block the loop for up to 5 s. With the device unplugged it returns at once.
        The regular close is `aclose`.
        """
        if self._closed:
            return
        self._closing = True
        _close_quietly(self._shutdown())

    def _shutdown(self) -> int:
        """Everything from closing except the `os.close` itself; returns the descriptor to close."""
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
        """Bytes in the kernel's output queue (`TIOCOUTQ`).

        A pseudo-terminal always reports 0 (bytes land straight in the other side's input buffer),
        so in tests on pseudo-terminals nothing is discarded on close.
        """
        try:
            raw = fcntl.ioctl(self._fd, termios.TIOCOUTQ, struct.pack("i", 0))
        except OSError:
            return 0
        return int(struct.unpack("i", raw)[0])

    # --- state ---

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
        """First I/O error: the port is unusable until closed, waiting callers get the error."""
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
    """After a cancelled `open`: closes the descriptor if the thread managed to open it."""
    if opening.cancelled() or opening.exception() is not None:
        return
    _close_quietly(opening.result())


def modemmanager_active(command: Sequence[str]) -> bool:
    """Whether `systemctl is-active ModemManager` says `active` (no program or an error: no)."""
    try:
        result = subprocess.run(
            list(command),
            capture_output=True,
            text=True,
            check=False,
            timeout=SYSTEMCTL_TIMEOUT_S,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.stdout.strip() == "active"


def _rules_files(directory: Path) -> list[Path]:
    """The `*.rules` files of one directory by name (an unreadable directory: none)."""
    try:
        return sorted(directory.glob("*.rules"))
    except OSError:
        return []


def _file_has_rule(rules: Path, tokens: Sequence[str]) -> bool:
    """Whether `rules` has a line (not a comment) with every token (an unreadable file: no)."""
    try:
        lines = rules.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    for line in lines:
        text = line.strip()
        if not text.startswith("#") and all(token in text for token in tokens):
            return True
    return False


def _has_rule(rule_dirs: Iterable[Path], tokens: Sequence[str]) -> bool:
    """Whether a `*.rules` file in `rule_dirs` has a line (not a comment) with every token."""
    return any(
        _file_has_rule(rules, tokens)
        for directory in rule_dirs
        for rules in _rules_files(directory)
    )


def _effective_rules(rule_dirs: Iterable[Path]) -> list[Path]:
    """The rule files udev reads, by name: a name in a directory of higher precedence (the earlier
    one in `rule_dirs`: /etc, /run, /usr/lib, /lib) masks the same name further on (e.g. a link
    to /dev/null in /etc)."""
    chosen: dict[str, Path] = {}
    for directory in rule_dirs:
        for rules in _rules_files(directory):
            chosen.setdefault(rules.name, rules)
    return [chosen[name] for name in sorted(chosen)]


def access_rule_command() -> str:
    """Writes `UDEV_RULE` to `UDEV_RULE_FILE` and applies it to a board already plugged in."""
    return (
        f"echo {shlex.quote(UDEV_RULE)} | sudo tee {shlex.quote(str(UDEV_RULE_FILE))} > /dev/null"
        " && sudo udevadm control --reload-rules && sudo udevadm trigger"
    )


class LinuxSerialPorts:
    """Board ports from sysfs, opened as `SerialPort`; ModemManager and udev rules for doctor."""

    def __init__(
        self,
        *,
        sysfs_root: Path = Path("/sys"),
        dev_root: Path = Path("/dev"),
        rule_dirs: Sequence[Path] = UDEV_RULE_DIRS,
        modemmanager_command: Sequence[str] = MODEMMANAGER_COMMAND,
    ) -> None:
        self.sysfs_root = sysfs_root
        self.dev_root = dev_root
        self.rule_dirs = tuple(rule_dirs)
        self.modemmanager_command = tuple(modemmanager_command)

    def candidates(self) -> list[PortCandidate]:
        return _find_candidates(self.sysfs_root, self.dev_root)

    async def open(self, path: Path) -> SerialPort:
        return await SerialPort.open(path)

    def looks_like_port(self, path: str) -> bool:
        return _PORT_PATH.fullmatch(path) is not None

    async def diagnose(self) -> list[Check]:
        # In a thread: `systemctl` and the rule files block, and the daemon's loop runs this too
        # (the settings panel's status).
        return [await asyncio.to_thread(self._check_modemmanager)]

    def access_rule(self) -> AccessRule:
        """The udev rule with `ID_MM_DEVICE_IGNORE` and `uaccess` for the board (a rule from before
        the rename counts too: the content matters, not the file name). Only files udev reads
        count (`_effective_rules`), and only those before `UACCESS_BEFORE`: `uaccess` takes effect
        in systemd's 73-seat-late.rules."""
        present = any(
            rules.name < UACCESS_BEFORE and _file_has_rule(rules, _ACCESS_TOKENS)
            for rules in _effective_rules(self.rule_dirs)
        )
        return AccessRule(present=present, command=access_rule_command())

    def _check_modemmanager(self) -> Check:
        """ModemManager must not probe the board (303a): inactive or a udev rule skips it."""
        if not modemmanager_active(self.modemmanager_command):
            return Check("check_name.usb_modemmanager", True, "check.modemmanager_inactive")
        if _has_rule(self.rule_dirs, _IGNORE_TOKENS):
            return Check("check_name.usb_modemmanager", True, "check.udev_rule_present")
        return Check("check_name.usb_modemmanager", False, "check.modemmanager_no_rule")
