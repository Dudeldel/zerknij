"""Flashing the installer's firmware onto the board with esptool (installer plan, I4).

`FirmwareFlasher` runs `python -m esptool ... write-flash 0x0 <image>` of the installed bundle as a
child in its own process group, while the USB link has released the board's port
(`UsbDisplayLink.port_released`), and follows its output: the progress of the write
(`parse_progress`), and the last non-empty line, which is the error shown when esptool fails.

esptool 5 writes one line per progress update when its output is not a terminal (the daemon reads
a pipe), e.g. `Writing at 0x0001c459 ━╸    5.3% 32.00kB/605.90kB [0s] `; on a terminal it redraws
the line in place (`\\r`, ANSI codes), which the reader and the parser also take.
"""

from __future__ import annotations

import asyncio
import codecs
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, Literal

import structlog

from zerknij.core.clock import Clock, SystemClock
from zerknij.paths import BundleFirmware
from zerknij.platform.processes import group_spawn_kwargs, kill_group
from zerknij.usblink.link import UsbDisplayLink

__all__ = ["FirmwareFlasher", "FlashState", "esptool_argv", "parse_progress"]

log = structlog.get_logger(__name__)

FlashState = Literal["idle", "flashing", "failed", "done"]
Spawn = Callable[..., Awaitable[asyncio.subprocess.Process]]

ERROR_MAX = 200  # characters of esptool's last line kept as the error
# How long `aclose` waits for the run to end after killing the child, before cancelling it.
CLOSE_WAIT_S = 2.0
_READ_CHUNK = 4096
_LINE_MAX = 64 * 1024  # a longer run without a line break counts as a line

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_WRITING = re.compile(r"writing at 0x[0-9a-f]+\b", re.IGNORECASE)
_PERCENT = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s?%")
_BREAK = re.compile(r"[\r\n]")


def esptool_argv(python: Path, port: str, image: Path) -> list[str]:
    """The command writing `image` at 0x0 of the ESP32-S3 on `port` (esptool 5 option forms)."""
    return [
        str(python),
        "-X",
        "utf8",
        "-m",
        "esptool",
        "--chip",
        "esp32s3",
        "--port",
        port,
        "--before",
        "default-reset",
        "--after",
        "hard-reset",
        "write-flash",
        "0x0",
        str(image),
    ]


def parse_progress(line: str) -> int | None:
    """The percentage (0-100, whole) of a write progress line, None for any other line.

    A progress line starts with `Writing at 0x<address>` and holds exactly one percentage, as
    `45.3%` (esptool 5) or `(45 %)` (esptool 4); of in-place redraws (`\\r`) the last counts.
    """
    text = _ANSI.sub("", line).rstrip("\r\n").rsplit("\r", 1)[-1].strip()
    if _WRITING.match(text) is None:
        return None
    found = _PERCENT.findall(text)
    if len(found) != 1:
        return None
    value = float(found[0])
    return int(value) if value <= 100 else None


def _printable(line: str) -> str:
    """A line of output as the error text: no ANSI codes or control characters, trimmed, cut."""
    text = "".join(ch for ch in _ANSI.sub("", line) if ch.isprintable())
    return text.strip()[:ERROR_MAX]


async def _lines(stream: asyncio.StreamReader) -> AsyncIterator[str]:
    """The stream's lines (UTF-8, errors replaced), split at `\\n` and `\\r` alike."""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    pending = ""
    while True:
        chunk = await stream.read(_READ_CHUNK)
        pending += decoder.decode(chunk, final=not chunk)
        *complete, pending = _BREAK.split(pending)
        for line in complete:
            yield line
        if len(pending) > _LINE_MAX:
            yield pending
            pending = ""
        if not chunk:
            if pending:
                yield pending
            return


class FirmwareFlasher:
    """One flash at a time of the bundle's firmware; the board wizard reads its state.

    `state`: idle, then flashing, then done or failed (a new `start` begins again); `progress`:
    the percentage of the write (0-100); `error`: esptool's last non-empty line (or the class of
    the error that kept it from starting); `finished_at`: `clock.monotonic()` of a success.
    """

    def __init__(
        self,
        firmware: BundleFirmware,
        *,
        python: Path,
        link: UsbDisplayLink | None,
        spawn: Spawn = asyncio.create_subprocess_exec,
        clock: Clock | None = None,
    ) -> None:
        self.firmware = firmware
        self._python = python
        self._link = link
        self._spawn = spawn
        self._clock = clock or SystemClock()
        self.state: FlashState = "idle"
        self.progress = 0
        self.error: str | None = None
        self.finished_at: float | None = None
        self._task: asyncio.Task[None] | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._closed = False

    def start(self, port: str) -> bool:
        """Starts flashing through `port`; False while a flash runs (or after `aclose`)."""
        if self.state == "flashing" or self._closed:
            return False
        self.state = "flashing"
        self.progress = 0
        self.error = None
        self.finished_at = None
        self._task = asyncio.create_task(self._run(port))
        return True

    async def aclose(self) -> None:
        """Daemon stop: kills esptool's process group and waits for the run (the link resumed)."""
        self._closed = True
        task = self._task
        if task is None:
            return
        if self._process is not None and self._process.returncode is None:
            kill_group(self._process)
        _, pending = await asyncio.wait({task}, timeout=CLOSE_WAIT_S)
        for left in pending:
            left.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def _run(self, port: str) -> None:
        log.info("firmware_flash_started", port=port)
        try:
            if self._link is None:
                code, last = await self._flash(port)
            else:
                async with self._link.port_released():
                    code, last = await self._flash(port)
        except asyncio.CancelledError:
            self._failed(None, "CancelledError")
            raise
        except Exception as exc:  # OSError of the spawn, or anything unexpected
            self._failed(None, type(exc).__name__)
            return
        if code == 0:
            self.state = "done"
            self.finished_at = self._clock.monotonic()
            log.info("firmware_flash_done")
        else:
            self._failed(code, last)

    def _failed(self, code: int | None, error: str | None) -> None:
        self.state = "failed"
        self.error = error
        log.warning("firmware_flash_failed", exit_code=code)

    async def _flash(self, port: str) -> tuple[int, str | None]:
        """Runs esptool to its end: its exit code and last non-empty line of output. The child is
        killed if this is cancelled."""
        argv = esptool_argv(self._python, port, self.firmware.file)
        kwargs: dict[str, Any] = {
            "stdin": asyncio.subprocess.DEVNULL,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.STDOUT,
            **group_spawn_kwargs(),
        }
        process = await self._spawn(*argv, **kwargs)
        self._process = process
        last: str | None = None
        try:
            assert process.stdout is not None
            async for line in _lines(process.stdout):
                percent = parse_progress(line)
                if percent is not None:
                    self.progress = percent
                text = _printable(line)
                if text:
                    last = text
            return await process.wait(), last
        finally:
            if process.returncode is None:
                kill_group(process)
                await asyncio.shield(process.wait())
            self._process = None
