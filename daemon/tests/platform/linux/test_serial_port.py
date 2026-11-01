"""Serial port on a pseudo-terminal pair: raw mode, I/O via the loop, error kinds."""

import asyncio
import fcntl
import os
import termios
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.helpers.serial import FakeSysfs, PtyPair, pty_pair
from tests.helpers.wait import wait_until
from zerknij.platform.linux.serial import LinuxSerialPorts, SerialPort
from zerknij.platform.serial import PortError, SerialPortHandle

pytestmark = pytest.mark.linux_only


@pytest.fixture
def pair() -> Iterator[PtyPair]:
    with pty_pair() as p:
        yield p


async def test_bytes_flow_both_ways(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        everything = bytes(range(256)) + b"\r\n\x03\x04\x11\x13"
        port.write(everything)
        assert await pair.read_exactly(len(everything)) == everything

        pair.write(everything)
        received = bytearray()
        while len(received) < len(everything):
            received += await asyncio.wait_for(port.read(), 2.0)
        assert bytes(received) == everything
    finally:
        port.close()


async def test_open_through_dev_symlink(tmp_path: Path, pair: PtyPair) -> None:
    fake = FakeSysfs(tmp_path)
    fake.add_device("ttyACM0", target=pair.path)
    port = await SerialPort.open(fake.dev_root / "ttyACM0")
    try:
        port.write(b"abc")
        assert await pair.read_exactly(3) == b"abc"
    finally:
        port.close()


async def test_termios_raw_with_clocal_and_hupcl(pair: PtyPair) -> None:
    attrs = termios.tcgetattr(pair.fd)
    attrs[2] &= ~(termios.CLOCAL | termios.HUPCL)
    attrs[3] |= termios.ICANON | termios.ECHO
    termios.tcsetattr(pair.fd, termios.TCSANOW, attrs)
    speed_before = termios.tcgetattr(pair.fd)[4:6]

    port = await SerialPort.open(pair.path)
    try:
        iflag, oflag, cflag, lflag, ispeed, ospeed, _cc = termios.tcgetattr(pair.fd)
        assert cflag & termios.CLOCAL
        assert cflag & termios.HUPCL
        assert cflag & termios.CREAD
        assert cflag & termios.CSIZE == termios.CS8
        assert not cflag & termios.PARENB
        assert not lflag & (termios.ICANON | termios.ECHO | termios.ISIG | termios.IEXTEN)
        assert not oflag & termios.OPOST
        assert not iflag & (termios.IXON | termios.IXOFF | termios.ICRNL | termios.ISTRIP)
        # Speed unchanged: cdc_acm drops DTR only at speed 0.
        assert [ispeed, ospeed] == speed_before
    finally:
        port.close()


async def test_open_does_not_touch_modem_lines(
    pair: PtyPair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DTR and RTS stay as the kernel set them: no TIOCMBIS, TIOCMBIC or TIOCMSET."""
    calls: list[int] = []
    real_ioctl = fcntl.ioctl

    def recording_ioctl(fd: int, request: int, *args: Any) -> Any:
        calls.append(request)
        return real_ioctl(fd, request, *args)

    monkeypatch.setattr(fcntl, "ioctl", recording_ioctl)
    port = await SerialPort.open(pair.path)
    port.set_exclusive()
    port.write(b"x")
    await port.drain_below(1)
    port.close()

    forbidden = {termios.TIOCMBIS, termios.TIOCMBIC, termios.TIOCMSET}
    assert not forbidden & set(calls)


async def test_large_write_reaches_slow_reader(pair: PtyPair) -> None:
    payload = bytes(range(256)) * (8 * 1024)  # 2 MiB
    port = await SerialPort.open(pair.path)
    try:
        start_progress = port.last_progress
        port.write(payload)
        assert port.pending == len(payload)

        received = bytearray()
        pendings = [port.pending]
        progresses = [port.last_progress]
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 20.0
        while len(received) < len(payload):
            assert loop.time() < deadline, "the 2 MiB write did not arrive within 20 s"
            chunk = pair.read_now(4096)
            if chunk:
                received += chunk
            else:
                await asyncio.sleep(0.001)
            pendings.append(port.pending)
            progresses.append(port.last_progress)

        assert bytes(received) == payload
        await port.drain_below(1)
        assert port.pending == 0
        assert pendings == sorted(pendings, reverse=True)
        assert pendings[-1] < pendings[0]
        assert progresses == sorted(progresses)
        assert port.last_progress > start_progress
    finally:
        port.close()


async def test_write_is_buffered_synchronously(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        port.write(b"one")
        port.write(b"")
        port.write(bytearray(b"two"))
        # The bytes are in the buffer right away, before the loop gets control.
        assert port.pending == 6
        assert await pair.read_exactly(6) == b"onetwo"
        await wait_until(lambda: port.pending == 0)
    finally:
        port.close()


async def test_write_copies_mutable_data(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        data = bytearray(b"abc")
        port.write(data)
        data[:] = b"xyz"
        assert await pair.read_exactly(3) == b"abc"
    finally:
        port.close()


async def test_last_progress_starts_when_buffer_fills_again(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        port.write(b"a")
        await port.drain_below(1)
        before = port.last_progress
        await asyncio.sleep(0.02)
        port.write(b"b")
        # An empty buffer does not count as no progress: the countdown starts from this write.
        assert port.last_progress >= before + 0.015
    finally:
        port.close()


async def test_drain_below_waits_for_reader(pair: PtyPair) -> None:
    payload = b"z" * (256 * 1024)
    port = await SerialPort.open(pair.path)
    try:
        port.write(payload)
        drain = asyncio.create_task(port.drain_below(1024))
        await asyncio.sleep(0.05)
        assert not drain.done()  # nobody reads, the pseudo-terminal buffer is full

        received = bytearray()
        while not drain.done():
            received += pair.read_now()
            await asyncio.sleep(0.001)
        await drain
        assert port.pending < 1024
    finally:
        port.close()


async def test_drain_below_rejects_non_positive_limit(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        with pytest.raises(ValueError):
            await port.drain_below(0)
    finally:
        port.close()


async def test_read_waits_for_data(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        reading = asyncio.create_task(port.read())
        await asyncio.sleep(0.05)
        assert not reading.done()
        pair.write(b"hi")
        assert await asyncio.wait_for(reading, 2.0) == b"hi"
    finally:
        port.close()


async def test_cancelled_read_can_be_repeated(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(port.read(), 0.05)
        pair.write(b"ok")
        assert await asyncio.wait_for(port.read(), 2.0) == b"ok"
    finally:
        port.close()


async def test_closing_test_side_gives_gone_on_read(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        reading = asyncio.create_task(port.read())
        await asyncio.sleep(0.02)
        pair.close_test_side()
        with pytest.raises(PortError) as info:
            await asyncio.wait_for(reading, 2.0)
        assert info.value.kind == "gone"
    finally:
        port.close()


async def test_read_after_test_side_closed_gives_gone(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        pair.close_test_side()
        with pytest.raises(PortError) as info:
            await asyncio.wait_for(port.read(), 2.0)
        assert info.value.kind == "gone"
    finally:
        port.close()


async def test_write_error_surfaces_in_drain_and_read(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        pair.close_test_side()
        port.write(b"lost")
        with pytest.raises(PortError) as drained:
            await asyncio.wait_for(port.drain_below(1), 2.0)
        assert drained.value.kind == "gone"
        with pytest.raises(PortError) as read:
            await asyncio.wait_for(port.read(), 2.0)
        assert read.value.kind == "gone"
        with pytest.raises(PortError) as written:
            port.write(b"more")
        assert written.value.kind == "gone"
    finally:
        port.close()


async def test_open_missing_file_gives_gone(tmp_path: Path) -> None:
    with pytest.raises(PortError) as info:
        await SerialPort.open(tmp_path / "ttyACM0")
    assert info.value.kind == "gone"


async def test_open_without_permission_gives_permission(tmp_path: Path) -> None:
    path = tmp_path / "ttyACM0"
    path.write_bytes(b"")
    path.chmod(0)
    with pytest.raises(PortError) as info:
        await SerialPort.open(path)
    assert info.value.kind == "permission"


async def test_open_regular_file_gives_io(tmp_path: Path) -> None:
    path = tmp_path / "ttyACM0"
    path.write_bytes(b"")
    with pytest.raises(PortError) as info:
        await SerialPort.open(path)
    assert info.value.kind == "io"


async def test_error_message_has_only_constants(tmp_path: Path) -> None:
    with pytest.raises(PortError) as info:
        await SerialPort.open(tmp_path / "secret-name" / "ttyACM0")
    assert "secret-name" not in str(info.value)
    assert str(info.value) == "gone (ENOENT)"


async def test_exclusive_port_refuses_second_open(pair: PtyPair) -> None:
    first = await SerialPort.open(pair.path)
    try:
        second = await SerialPort.open(pair.path)  # without exclusive mode a second open works
        second.close()

        first.set_exclusive()
        with pytest.raises(PortError) as info:
            await SerialPort.open(pair.path)
        assert info.value.kind == "busy"
        # Another program gets EBUSY too.
        with pytest.raises(OSError) as raw:
            os.open(pair.path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        assert raw.value.errno == 16  # EBUSY

        first.write(b"still")
        assert await pair.read_exactly(5) == b"still"
    finally:
        first.close()

    # After closing, the port can be opened again.
    again = await SerialPort.open(pair.path)
    again.close()


async def test_close_is_idempotent_and_unregisters(pair: PtyPair) -> None:
    loop = asyncio.get_running_loop()
    port = await SerialPort.open(pair.path)
    fd = port._fd
    reading = asyncio.create_task(port.read())
    await asyncio.sleep(0.01)
    port.write(b"x" * (256 * 1024))  # writer registered, because the pseudo-terminal buffer is full
    await asyncio.sleep(0.01)
    assert port.pending > 0

    port.close()
    port.close()

    with pytest.raises(PortError):
        await asyncio.wait_for(reading, 1.0)
    assert not loop.remove_reader(fd)
    assert not loop.remove_writer(fd)
    with pytest.raises(OSError):
        os.fstat(fd)
    with pytest.raises(PortError):
        port.write(b"y")
    with pytest.raises(PortError):
        await port.read()
    with pytest.raises(PortError):
        await port.drain_below(1)
    assert port.pending == 0


async def test_aclose_delivers_written_frame(pair: PtyPair) -> None:
    """`aclose` hands the whole buffer to the kernel; the pseudo-terminal reports no queue
    (`TIOCOUTQ` = 0), so nothing is dropped and the test side reads the frame after closing."""
    port = await SerialPort.open(pair.path)
    port.write(b"end-frame")
    await port.aclose(1.0)
    assert await pair.read_exactly(9) == b"end-frame"
    await port.aclose(1.0)  # idempotent
    port.close()


async def test_aclose_waits_for_large_buffer(pair: PtyPair) -> None:
    payload = b"q" * (128 * 1024)
    port = await SerialPort.open(pair.path)
    port.write(payload)
    closing = asyncio.create_task(port.aclose(5.0))
    received = await pair.read_exactly(len(payload))
    await closing
    assert received == payload


async def test_aclose_waits_for_kernel_queue_without_flush(
    pair: PtyPair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """URBs in flight (cdc_acm): `aclose` waits until the kernel queue empties, without dropping."""
    flushed: list[int] = []
    monkeypatch.setattr(termios, "tcflush", lambda fd, queue: flushed.append(queue))
    port = await SerialPort.open(pair.path)
    queue = [1280, 1280, 640, 64]
    reads: list[int] = []

    def fake_queue() -> int:
        value = queue.pop(0) if queue else 0
        reads.append(value)
        return value

    monkeypatch.setattr(port, "_kernel_out_queue", fake_queue)
    port.write(b"end")
    await port.aclose(1.0)

    assert flushed == []
    assert reads[:5] == [1280, 1280, 640, 64, 0]
    assert await pair.read_exactly(3) == b"end"
    with pytest.raises(PortError):
        port.write(b"x")


async def test_aclose_flushes_queue_stuck_past_timeout(
    pair: PtyPair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The board does not receive: after the limit the kernel queue is dropped, port closed."""
    flushed: list[int] = []
    monkeypatch.setattr(termios, "tcflush", lambda fd, queue: flushed.append(queue))
    port = await SerialPort.open(pair.path)
    fd = port._fd
    monkeypatch.setattr(port, "_kernel_out_queue", lambda: 1280)
    loop = asyncio.get_running_loop()
    started = loop.time()
    await port.aclose(0.2)
    elapsed = loop.time() - started

    assert flushed == [termios.TCOFLUSH]
    assert 0.15 <= elapsed <= 0.2 + 0.15
    with pytest.raises(OSError):
        os.fstat(fd)


async def test_aclose_rejects_writes_while_waiting(
    pair: PtyPair, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = await SerialPort.open(pair.path)
    monkeypatch.setattr(port, "_kernel_out_queue", lambda: 1)
    monkeypatch.setattr(termios, "tcflush", lambda fd, queue: None)
    closing = asyncio.create_task(port.aclose(0.2))
    await asyncio.sleep(0.02)
    with pytest.raises(PortError):
        port.write(b"late")
    port.close()  # close from the error path during `aclose`
    await closing


async def test_aclose_after_error_closes_at_once(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    pair.close_test_side()
    port.write(b"lost")
    with pytest.raises(PortError):
        await port.drain_below(1)
    loop = asyncio.get_running_loop()
    started = loop.time()
    await port.aclose(5.0)
    assert loop.time() - started < 1.0


async def test_cancelled_read_after_wakeup_keeps_bytes(pair: PtyPair) -> None:
    """The loop reader only wakes `read`; cancelling after the wake-up does not lose bytes."""
    port = await SerialPort.open(pair.path)
    try:
        reading = asyncio.create_task(port.read())
        await asyncio.sleep(0.02)
        pair.write(b"abc")
        # Deliberately blocking: bytes reach the port and the loop does not get control.
        time.sleep(0.02)  # noqa: ASYNC251
        port._on_readable()  # wake-up before the task gets control
        reading.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reading
        assert await asyncio.wait_for(port.read(), 1.0) == b"abc"
    finally:
        port.close()


async def test_read_cancel_race_loses_nothing(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        expected = bytearray()
        received = bytearray()
        for attempt in range(300):
            data = attempt.to_bytes(2, "big")
            expected += data
            pair.write(data)
            reading = asyncio.create_task(port.read())
            for _ in range(attempt % 4):
                await asyncio.sleep(0)
            reading.cancel()
            try:
                received += await reading
            except asyncio.CancelledError:
                pass
        while len(received) < len(expected):
            received += await asyncio.wait_for(port.read(), 1.0)
        assert bytes(received) == bytes(expected)
    finally:
        port.close()


async def test_cancelled_open_closes_descriptor(pair: PtyPair) -> None:
    opening = asyncio.create_task(SerialPort.open(pair.path))
    await asyncio.sleep(0)
    opening.cancel()
    with pytest.raises(asyncio.CancelledError):
        await opening
    await asyncio.sleep(0.2)  # the thread finishes the open, the callback closes the descriptor
    # Exclusive mode from the new open works, so nobody else holds the port.
    port = await SerialPort.open(pair.path)
    port.set_exclusive()
    port.close()
    assert _descriptors_of(pair.path, skip=pair._slave_fd) == []


def _descriptors_of(path: Path, *, skip: int) -> list[int]:
    """Open file descriptors of the test process pointing at `path` (except `skip`)."""
    found = []
    for name in os.listdir("/proc/self/fd"):
        fd = int(name)
        try:
            target = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            continue
        if fd != skip and target == str(path):
            found.append(fd)
    return found


async def test_close_flushes_stuck_kernel_queue(
    pair: PtyPair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The board does not receive: unsent kernel bytes are dropped so `close` does not wait."""
    flushed: list[int] = []
    monkeypatch.setattr(termios, "tcflush", lambda fd, queue: flushed.append(queue))
    port = await SerialPort.open(pair.path)
    monkeypatch.setattr(port, "_kernel_out_queue", lambda: 1280)
    port.close()
    assert flushed == [termios.TCOFLUSH]


async def test_written_counts_bytes_handed_to_kernel(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        assert (port.written, port.end_mark) == (0, 0)
        port.write(b"abc")
        mark = port.end_mark
        assert mark == 3
        await asyncio.wait_for(port.wait_written(mark), 2.0)
        assert port.written == 3 and port.pending == 0
        assert await pair.read_exactly(3) == b"abc"
        await port.wait_written(1)  # already satisfied: without waiting
    finally:
        port.close()


async def test_wait_written_waits_for_reader_and_fails_on_close(pair: PtyPair) -> None:
    port = await SerialPort.open(pair.path)
    try:
        port.write(b"x" * 200_000)  # more than the pseudo-terminal holds without reading
        mark = port.end_mark
        waiter = asyncio.ensure_future(port.wait_written(mark))
        await asyncio.sleep(0.05)
        assert not waiter.done()
        port.close()
        with pytest.raises(PortError):
            await asyncio.wait_for(waiter, 1.0)
    finally:
        port.close()


# --- LinuxSerialPorts ---------------------------------------------------------------------------


async def test_serial_ports_open_gives_a_working_handle(tmp_path: Path, pair: PtyPair) -> None:
    fake = FakeSysfs(tmp_path)
    fake.add_device("ttyACM0", target=pair.path)
    ports = LinuxSerialPorts(sysfs_root=fake.sysfs_root, dev_root=fake.dev_root)
    (candidate,) = ports.candidates()
    port: SerialPortHandle = await ports.open(candidate.path)
    try:
        assert isinstance(port, SerialPort)
        port.write(b"abc")
        assert await pair.read_exactly(3) == b"abc"
    finally:
        port.close()


async def test_serial_ports_open_errors_are_port_errors(tmp_path: Path) -> None:
    with pytest.raises(PortError) as info:
        await LinuxSerialPorts().open(tmp_path / "ttyACM0")
    assert info.value.kind == "gone"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/dev/ttyACM0", True),
        ("/dev/ttyACM12", True),
        ("/dev/ttyACM", False),
        ("/dev/ttyACM0/../x", False),
        ("/dev/ttyUSB0", False),
        ("x /dev/ttyACM0", False),
        ("/dev/ttyACM0\n", False),
        ("\x1b[31m", False),
    ],
)
def test_looks_like_port(path: str, expected: bool) -> None:
    assert LinuxSerialPorts().looks_like_port(path) is expected
