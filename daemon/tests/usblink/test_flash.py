"""`usblink/flash.py`: the esptool command, the progress parser and `FirmwareFlasher`.

The fake esptool is `tests/helpers/fake_esptool.py` run by `sys.executable`: it prints a fixture of
esptool's output (`tests/fixtures/esptool/`) and exits with a given code. The link is a stand-in
that records when the port is released and resumed (the real release: `test_link_release.py`).
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, cast

import pytest
from structlog.testing import capture_logs

from tests.helpers.clock import FakeClock
from tests.helpers.wait import wait_until
from zerknij.paths import BundleFirmware
from zerknij.usblink.flash import FirmwareFlasher, esptool_argv, parse_progress
from zerknij.usblink.link import UsbDisplayLink

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "esptool"
FAKE_ESPTOOL = Path(__file__).resolve().parents[1] / "helpers" / "fake_esptool.py"
PYTHON = Path("C:/Zerknij/runtime/python.exe")
IMAGE = Path("C:/Zerknij/share/firmware/zerknij-a9a2d2b.bin")
FIRMWARE = BundleFirmware(file=IMAGE, version="a9a2d2b")
# The error line of `write_flash_failed.txt` (not pySerial's note or the troubleshooting link after it).
FAILED_LINE = (
    "ERROR: A serial exception error occurred: could not open port 'COM5': "
    "FileNotFoundError(2, 'The system cannot find the file specified.', None, 2)"
)
# The percentages of the 38 progress lines of `write_flash.txt` (recorded on the board), in order.
WRITE_FLASH_PROGRESS = [
    2, 5, 7, 10, 13, 15, 18, 21, 23, 26, 29, 31, 34, 36, 39, 42, 44, 47, 50,
    52, 55, 58, 60, 63, 65, 68, 71, 73, 76, 79, 81, 84, 87, 89, 92, 94, 97, 100,
]  # fmt: skip
# The percentages of the 16 progress lines of `write_flash_failed.txt` (synthetic, another image).
WRITE_FLASH_FAILED_PROGRESS = [2, 5, 7, 10, 13, 15, 18, 21, 23, 26, 29, 31, 34, 37, 39, 42]


class FakeLink:
    """`UsbDisplayLink.port_released` as a record: what happened, and whether it is released."""

    def __init__(self) -> None:
        self.events: list[str] = []
        self.released = False

    @contextlib.asynccontextmanager
    async def port_released(self) -> AsyncIterator[None]:
        if self.released:
            raise RuntimeError("released twice")
        self.released = True
        self.events.append("released")
        try:
            yield
        finally:
            self.released = False
            self.events.append("resumed")


class FakeEsptool:
    """A `spawn` for `FirmwareFlasher`: records the argv and runs the fake esptool instead."""

    def __init__(self, fixture: str, code: int = 0, *, hang: bool = False, link: Any = None):
        self.fixture = FIXTURES / fixture
        self.code = code
        self.hang = hang
        self.link = link
        self.calls: list[tuple[str, ...]] = []
        self.released_at_spawn: list[bool] = []
        self.kwargs: list[dict[str, Any]] = []
        self.processes: list[asyncio.subprocess.Process] = []

    async def __call__(self, *argv: str, **kwargs: Any) -> asyncio.subprocess.Process:
        self.calls.append(argv)
        self.kwargs.append(kwargs)
        self.released_at_spawn.append(self.link is not None and self.link.released)
        args = [str(FAKE_ESPTOOL), str(self.fixture), str(self.code)]
        if self.hang:
            args.append("hang")
        process = await asyncio.create_subprocess_exec(sys.executable, *args, **kwargs)
        self.processes.append(process)
        return process


def flasher(spawn: Any, link: FakeLink | None, clock: FakeClock | None = None) -> FirmwareFlasher:
    return FirmwareFlasher(
        FIRMWARE,
        python=PYTHON,
        link=cast(UsbDisplayLink | None, link),
        spawn=spawn,
        clock=clock or FakeClock(),
    )


async def finished(flash: FirmwareFlasher) -> None:
    await wait_until(lambda: flash.state in ("done", "failed"), timeout=10)


def fixture_lines(name: str) -> list[str]:
    return (FIXTURES / name).read_text(encoding="utf-8").splitlines()


# --- command and parser ------------------------------------------------------------------------


def test_argv() -> None:
    assert esptool_argv(PYTHON, "COM5", IMAGE) == [
        str(PYTHON),
        "-s",
        "-X",
        "utf8",
        "-m",
        "esptool",
        "--chip",
        "esp32s3",
        "--port",
        "COM5",
        "--before",
        "default-reset",
        "--after",
        "hard-reset",
        "write-flash",
        "0x0",
        str(IMAGE),
    ]


def test_parse_progress_on_recorded_lines() -> None:
    lines = fixture_lines("write_flash.txt")
    assert lines[0].startswith("# ")  # the header saying how the fixture was made
    parsed = [parse_progress(line) for line in lines]
    assert [value for value in parsed if value is not None] == WRITE_FLASH_PROGRESS
    for line, value in zip(lines, parsed, strict=True):
        assert (value is not None) == line.startswith("Writing at "), line
    failed = [parse_progress(line) for line in fixture_lines("write_flash_failed.txt")]
    assert [value for value in failed if value is not None] == WRITE_FLASH_FAILED_PROGRESS
    # read-flash draws the same kind of bar, but only `Writing at` lines are write progress
    assert [parse_progress(line) for line in fixture_lines("read_flash.txt")] == [None] * len(
        fixture_lines("read_flash.txt")
    )


def test_parse_progress_ignores_other_lines() -> None:
    for line in (
        "",
        "   ",
        "# Writing at 0x00010000 45.0%",
        "esptool v5.6.0",
        "Compressed 967952 bytes to 620437...",
        "Wrote 967952 bytes (620437 compressed) at 0x00000000 in 9.8 seconds (792.1 kbit/s).",
        "Verifying written data...",
        "Hash of data verified.",
        "Hard resetting via RTS pin...",
        "Waiting for the chip to reconnect.......",
        "ERROR: A serial exception error occurred: 100% gone",
        "Writing at 0x00010000",  # no percentage
        "Writing at 0x00010000 12.0% then 13.0%",  # two: ambiguous
        "Writing at 0x00010000 250.0%",
        "Reading at 0x00010000 45.0%",
    ):
        assert parse_progress(line) is None, line


def test_parse_progress_on_similar_formats() -> None:
    assert parse_progress("Writing at 0x00010000... (45 %)") == 45  # esptool 4
    assert parse_progress("Writing at 0x00010000 [=====>    ] 45.9% 1.2MB/2.5MB [3s]") == 45
    assert parse_progress("  writing at 0x0001ABCD 100 %\r\n") == 100
    in_place = "\x1b[2K\rWriting at 0x00010000 ━━ 10.0% 1/9\r\x1b[2KWriting at 0x00020000 ━━ 20.0%"
    assert parse_progress(in_place) == 20  # a TTY's in-place redraws: the last one counts


# --- FirmwareFlasher ---------------------------------------------------------------------------


async def test_flash_success_releases_and_resumes_link() -> None:
    link = FakeLink()
    spawn = FakeEsptool("write_flash.txt", link=link)
    clock = FakeClock()
    flash = flasher(spawn, link, clock)
    assert (flash.state, flash.progress, flash.error, flash.finished_at) == ("idle", 0, None, None)
    with capture_logs() as logs:
        assert flash.start("COM5") is True
        assert flash.state == "flashing"
        await finished(flash)
    assert spawn.calls == [tuple(esptool_argv(PYTHON, "COM5", IMAGE))]
    assert spawn.released_at_spawn == [True]
    assert link.events == ["released", "resumed"]
    assert (flash.state, flash.progress, flash.error) == ("done", 100, None)
    assert flash.finished_at == clock.monotonic()
    assert spawn.kwargs[0]["stdout"] == asyncio.subprocess.PIPE
    assert spawn.kwargs[0]["stderr"] == asyncio.subprocess.STDOUT
    events = [(e["event"], e.get("port")) for e in logs if e["event"].startswith("firmware_")]
    assert events == [("firmware_flash_started", "COM5"), ("firmware_flash_done", None)]


async def test_flash_failure_keeps_last_line() -> None:
    link = FakeLink()
    flash = flasher(FakeEsptool("write_flash_failed.txt", 1, link=link), link)
    with capture_logs() as logs:
        flash.start("COM5")
        await finished(flash)
    assert (flash.state, flash.progress, flash.error) == ("failed", 42, FAILED_LINE)
    assert flash.exit_code == 1
    assert flash.finished_at is None
    assert link.events == ["released", "resumed"]
    (failed,) = [e for e in logs if e["event"] == "firmware_flash_failed"]
    assert failed == {"event": "firmware_flash_failed", "exit_code": 1, "log_level": "warning"}


async def run_output(tmp_path: Path, output: bytes, code: int) -> FirmwareFlasher:
    """A flash whose esptool prints `output` and exits with `code`."""
    path = tmp_path / "out.txt"
    path.write_bytes(output)
    spawn = FakeEsptool("write_flash.txt", code)
    spawn.fixture = path
    flash = flasher(spawn, None)
    flash.start("COM5")
    await finished(flash)
    return flash


async def test_failure_shows_the_fatal_error_line(tmp_path: Path) -> None:
    output = (
        b"Connecting......\n"
        b"\n"
        b"A fatal error occurred: Failed to connect to ESP32-S3: No serial data received.\n"
        b"For troubleshooting steps visit: https://docs.espressif.com/x.html\n"
    )
    flash = await run_output(tmp_path, output, 2)
    assert flash.error == (
        "A fatal error occurred: Failed to connect to ESP32-S3: No serial data received."
    )
    # Two error lines: the last one; ANSI and control characters stripped before the prefix test.
    output = b"\x1b[31mERROR:\x1b[0m first\n\x07A fatal error occurred: second\nFor x\n"
    assert (await run_output(tmp_path, output, 2)).error == "A fatal error occurred: second"


async def test_failure_without_error_line_skips_the_pyserial_trailer(tmp_path: Path) -> None:
    output = (
        b"Writing at 0x00010000 10.0%\n"
        b"Something broke\n"
        b"Note: This error originates from pySerial. It is likely not a problem with esptool.\n"
        b"For troubleshooting steps visit: https://docs.espressif.com/x.html\n"
    )
    assert (await run_output(tmp_path, output, 1)).error == "Something broke"
    only_trailer = b"For troubleshooting steps visit: https://docs.espressif.com/x.html\n"
    assert (await run_output(tmp_path, only_trailer, 1)).error == only_trailer.decode().strip()


async def test_failure_without_output_gives_the_exit_code(tmp_path: Path) -> None:
    """No error line: `error` None, the wizard shows the exit code (`flash_exit_code`)."""
    flash = await run_output(tmp_path, b"", 3)
    assert (flash.state, flash.error, flash.exit_code) == ("failed", None, 3)
    blank = await run_output(tmp_path, b"\n  \n\x07\n", 5)
    assert (blank.error, blank.exit_code) == (None, 5)


async def test_progress_lines_are_no_error(tmp_path: Path) -> None:
    """Killed mid-write without an error line: the exit code, not the last progress line."""
    output = b"Writing at 0x00010000 \xe2\x94\x81 10.0% 16.00kB/605.90kB [0s] \n" * 3
    flash = await run_output(tmp_path, output, 9)
    assert (flash.progress, flash.error, flash.exit_code) == (10, None, 9)
    output = b"Compressed 967952 bytes to 620437...\n" + output
    assert (await run_output(tmp_path, output, 9)).error == "Compressed 967952 bytes to 620437..."


async def test_failure_line_is_cut_to_200_printable_characters(tmp_path: Path) -> None:
    output = tmp_path / "out.txt"
    output.write_bytes(
        b"Writing at 0x0 7.0%\n" + b"\x1b[31mE\x07" + "ż".encode() * 300 + b"\n\n  \n"
    )
    spawn = FakeEsptool("write_flash.txt", 2)
    spawn.fixture = output
    flash = flasher(spawn, None)
    flash.start("COM5")
    await finished(flash)
    assert flash.error == "E" + "ż" * 199


async def test_flash_spawn_error() -> None:
    link = FakeLink()

    async def missing(*_argv: str, **_kwargs: Any) -> asyncio.subprocess.Process:
        raise FileNotFoundError(2, "no such file", str(PYTHON))

    flash = flasher(missing, link)
    with capture_logs() as logs:
        flash.start("COM5")
        await finished(flash)
    assert (flash.state, flash.error) == ("failed", "FileNotFoundError")
    assert link.events == ["released", "resumed"]
    assert [e["event"] for e in logs if e["event"].startswith("firmware_")] == [
        "firmware_flash_started",
        "firmware_flash_failed",
    ]


async def test_start_while_flashing_returns_false() -> None:
    link = FakeLink()
    spawn = FakeEsptool("write_flash.txt", hang=True, link=link)
    flash = flasher(spawn, link)
    assert flash.start("COM5") is True
    assert flash.start("COM5") is False
    assert flash.start("COM6") is False
    await wait_until(lambda: flash.progress > 0, timeout=10)
    assert flash.start("COM5") is False
    assert len(spawn.calls) == 1
    await flash.aclose()
    assert len(spawn.calls) == 1


async def test_aclose_kills_child() -> None:
    link = FakeLink()
    spawn = FakeEsptool("write_flash.txt", hang=True, link=link)
    flash = flasher(spawn, link)
    flash.start("COM5")
    await wait_until(lambda: flash.progress == 5, timeout=10)  # the fixture's 2nd progress line
    loop = asyncio.get_running_loop()
    started = loop.time()
    await flash.aclose()
    assert loop.time() - started < 2
    (process,) = spawn.processes
    assert process.returncode is not None
    assert flash.state == "failed"
    assert link.events == ["released", "resumed"]
    assert flash.start("COM5") is False  # closed for good
    await flash.aclose()  # twice: nothing to do


async def test_cancelled_flash_resumes_link_and_kills_child() -> None:
    link = FakeLink()
    spawn = FakeEsptool("write_flash.txt", hang=True, link=link)
    flash = flasher(spawn, link)
    flash.start("COM5")
    await wait_until(lambda: flash.progress > 0, timeout=10)
    task = flash._task
    assert task is not None
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    (process,) = spawn.processes
    await asyncio.wait_for(process.wait(), timeout=5)
    assert link.events == ["released", "resumed"]
    assert flash.state == "failed"


async def test_flash_without_link() -> None:
    spawn = FakeEsptool("write_flash.txt")
    flash = flasher(spawn, None)
    flash.start("/dev/ttyACM0")
    await finished(flash)
    assert flash.state == "done"
    assert spawn.calls[0][spawn.calls[0].index("--port") + 1] == "/dev/ttyACM0"


@pytest.mark.parametrize("fixture", ["write_flash.txt", "write_flash_failed.txt", "read_flash.txt"])
def test_every_fixture_line_parses_or_is_ignored(fixture: str) -> None:
    """The review probe: the parser on every line of every fixture, without an exception."""
    for line in fixture_lines(fixture):
        value = parse_progress(line)
        assert value is None or 0 <= value <= 100
