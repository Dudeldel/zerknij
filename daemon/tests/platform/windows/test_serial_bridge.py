"""Threaded serial port bridge (`serial_bridge`) against a fake blocking port, on both systems.

The loop runs in debug mode: a thread that touched a future or called `call_soon` directly,
instead of going through `call_soon_threadsafe`, would raise there and fail the port.
"""

import asyncio
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import pytest
import structlog

from tests.helpers.fake_blocking_port import FakeBlockingPort, FakeWinError
from tests.helpers.wait import wait_until
from zerknij.platform.serial import PortError, SerialPortHandle
from zerknij.platform.windows import serial_bridge
from zerknij.platform.windows.serial_bridge import BlockingPort, ThreadedSerialPort

WAIT_S = 2.0


def _spin_until(predicate: Callable[[], bool]) -> None:
    """Waits without giving the loop control (blocking on purpose)."""
    deadline = time.monotonic() + WAIT_S
    while not predicate():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.001)


@pytest.fixture
def fake() -> Iterator[FakeBlockingPort]:
    port = FakeBlockingPort()
    yield port
    port.unblock()


@pytest.fixture
async def bridge(fake: FakeBlockingPort) -> AsyncIterator[ThreadedSerialPort]:
    loop = asyncio.get_running_loop()
    loop.set_debug(True)
    port = ThreadedSerialPort(fake, loop)
    yield port
    port.close()
    assert not any(thread.is_alive() for thread in port._threads)


def test_types_follow_the_protocols() -> None:
    def handle(port: ThreadedSerialPort) -> SerialPortHandle:
        return port

    def blocking(port: FakeBlockingPort) -> BlockingPort:
        return port

    assert handle and blocking


async def test_write_is_synchronous_and_pending_counts(
    fake: FakeBlockingPort, bridge: ThreadedSerialPort
) -> None:
    fake.hold_writes()
    data = bytearray(b"two")
    bridge.write(b"one")
    bridge.write(b"")
    bridge.write(data)
    data[:] = b"xyz"  # the buffer holds a copy
    # In the buffer before the loop or the writer thread gets control.
    assert bridge.pending == 6
    assert bridge.written == 0
    assert bridge.end_mark == 6
    await wait_until(lambda: fake.blocked_writes == 1)
    assert bridge.pending == 6  # held by the board: still the daemon's

    fake.release_writes()
    await wait_until(lambda: bridge.pending == 0)
    assert fake.received == b"onetwo"
    assert bridge.written == 6


async def test_written_and_end_mark_advance(
    fake: FakeBlockingPort, bridge: ThreadedSerialPort
) -> None:
    fake.limit_writes(3)
    marks: list[tuple[int, int, int]] = []
    payload = bytes(range(10))
    bridge.write(payload)
    end = bridge.end_mark
    assert end == 10
    deadline = time.monotonic() + WAIT_S
    while bridge.written < end:
        assert time.monotonic() < deadline
        marks.append((bridge.written, bridge.pending, bridge.end_mark))
        await asyncio.sleep(0)
    await asyncio.wait_for(bridge.wait_written(end), WAIT_S)
    assert (bridge.written, bridge.pending, bridge.end_mark) == (10, 0, 10)
    assert fake.received == payload
    assert fake.write_sizes == [3, 3, 3, 1]
    # Seen from the loop, progress only moves bytes from `pending` to `written`.
    assert all(written + pending == 10 for written, pending, _ in marks)
    assert all(mark == 10 for _, _, mark in marks)
    assert [w for w, _, _ in marks] == sorted(w for w, _, _ in marks)

    bridge.write(b"abc")
    assert bridge.end_mark == 13
    await asyncio.wait_for(bridge.wait_written(bridge.end_mark), WAIT_S)
    assert bridge.written == 13


async def test_large_write_goes_in_chunks(
    fake: FakeBlockingPort, bridge: ThreadedSerialPort
) -> None:
    payload = bytes(range(256)) * (8 * 1024)  # 2 MiB
    bridge.write(payload)
    await asyncio.wait_for(bridge.wait_written(bridge.end_mark), 10.0)
    assert fake.received == payload
    assert max(fake.write_sizes) == serial_bridge.WRITE_CHUNK == 64 * 1024


async def test_drain_below_and_wait_written_resolve(
    fake: FakeBlockingPort, bridge: ThreadedSerialPort
) -> None:
    with pytest.raises(ValueError):
        await bridge.drain_below(0)
    await asyncio.wait_for(bridge.drain_below(1), WAIT_S)  # empty buffer: at once
    await asyncio.wait_for(bridge.wait_written(0), WAIT_S)

    fake.hold_writes()
    fake.limit_writes(40)
    bridge.write(b"a" * 100)
    drain_half = asyncio.create_task(bridge.drain_below(50))
    drain_all = asyncio.create_task(bridge.drain_below(1))
    written_60 = asyncio.create_task(bridge.wait_written(60))
    written_all = asyncio.create_task(bridge.wait_written(bridge.end_mark))
    await asyncio.sleep(0.05)
    assert not any(t.done() for t in (drain_half, drain_all, written_60, written_all))

    fake.release_writes()
    await asyncio.wait_for(asyncio.gather(drain_half, drain_all, written_60, written_all), WAIT_S)
    assert bridge.pending == 0
    assert bridge.written == 100


async def test_read_returns_available_data(
    fake: FakeBlockingPort, bridge: ThreadedSerialPort
) -> None:
    reading = asyncio.create_task(bridge.read())
    await asyncio.sleep(0.05)
    assert not reading.done()
    fake.feed(b"hi")
    assert await asyncio.wait_for(reading, WAIT_S) == b"hi"

    # What arrived meanwhile comes back in one piece, never empty.
    fake.feed(b"one")
    fake.feed(b"two")
    await wait_until(lambda: fake.unread == 0)
    await asyncio.sleep(0.05)
    assert await asyncio.wait_for(bridge.read(), WAIT_S) == b"onetwo"

    # One caller at a time.
    first = asyncio.create_task(bridge.read())
    await asyncio.sleep(0.01)
    with pytest.raises(RuntimeError):
        await bridge.read()

    # A cancelled read loses nothing.
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(bridge.read(), 0.05)
    fake.feed(b"ok")
    assert await asyncio.wait_for(bridge.read(), WAIT_S) == b"ok"


async def test_reader_pauses_while_the_inbox_is_full(
    fake: FakeBlockingPort, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(serial_bridge, "INBOX_LIMIT", 4)
    monkeypatch.setattr(serial_bridge, "READ_CHUNK", 4)
    port = ThreadedSerialPort(fake, asyncio.get_running_loop())
    try:
        fake.feed(b"0123456789")
        await wait_until(lambda: fake.unread == 6)
        await asyncio.sleep(0.1)
        assert fake.unread == 6  # nobody reads: the reader thread waits instead of buffering

        received = bytearray()
        while len(received) < 10:
            received += await asyncio.wait_for(port.read(), WAIT_S)
        assert bytes(received) == b"0123456789"
    finally:
        port.close()
    assert not any(thread.is_alive() for thread in port._threads)


async def test_aclose_sends_pending_within_timeout(fake: FakeBlockingPort) -> None:
    loop = asyncio.get_running_loop()
    loop.set_debug(True)
    port = ThreadedSerialPort(fake, loop)
    fake.limit_writes(1000)
    payload = b"end-frame" * 1000
    port.write(payload)
    await port.aclose(WAIT_S)

    assert fake.received == payload
    assert fake.close_calls == 1
    assert not any(thread.is_alive() for thread in port._threads)
    with pytest.raises(PortError) as info:
        port.write(b"x")
    assert (info.value.kind, info.value.detail) == ("io", "closed")
    await port.aclose(WAIT_S)  # idempotent
    port.close()
    assert fake.close_calls == 1


async def test_aclose_rejects_writes_while_flushing(fake: FakeBlockingPort) -> None:
    loop = asyncio.get_running_loop()
    port = ThreadedSerialPort(fake, loop)
    fake.hold_writes()
    port.write(b"frame")
    closing = asyncio.create_task(port.aclose(WAIT_S))
    await asyncio.sleep(0.01)
    with pytest.raises(PortError) as info:
        port.write(b"late")
    assert (info.value.kind, info.value.detail) == ("io", "closed")
    fake.release_writes()
    await asyncio.wait_for(closing, WAIT_S)
    assert fake.received == b"frame"


async def test_aclose_times_out_and_closes(fake: FakeBlockingPort) -> None:
    loop = asyncio.get_running_loop()
    loop.set_debug(True)
    port = ThreadedSerialPort(fake, loop)
    fake.hold_writes()  # no write timeout: only a cancel ends the blocked write
    port.write(b"stuck")
    await wait_until(lambda: fake.blocked_writes == 1)

    started = loop.time()
    await asyncio.wait_for(port.aclose(0.05), WAIT_S)
    assert loop.time() - started < 1.0
    assert fake.received == b""
    assert fake.close_calls == 1
    assert fake.cancel_write_calls >= 1
    assert not any(thread.is_alive() for thread in port._threads)
    assert port.pending == 0

    fake.release_writes()
    await asyncio.sleep(0.05)
    assert fake.received == b""  # discarded, not sent after the close


async def test_aclose_zero_with_empty_buffer(fake: FakeBlockingPort) -> None:
    port = ThreadedSerialPort(fake, asyncio.get_running_loop())
    await asyncio.wait_for(port.aclose(0.0), WAIT_S)
    assert fake.close_calls == 1
    assert not any(thread.is_alive() for thread in port._threads)


async def test_close_discards_and_joins_threads(fake: FakeBlockingPort) -> None:
    loop = asyncio.get_running_loop()
    loop.set_debug(True)
    port = ThreadedSerialPort(fake, loop)
    reading = asyncio.create_task(port.read())
    fake.hold_writes()
    port.write(b"x" * 1000)
    drain = asyncio.create_task(port.drain_below(1))
    written = asyncio.create_task(port.wait_written(port.end_mark))
    await wait_until(lambda: fake.blocked_writes == 1 and fake.blocked_reads == 1)
    assert all(thread.is_alive() for thread in port._threads)

    started = time.monotonic()
    port.close()
    assert time.monotonic() - started < 1.0
    port.close()  # idempotent

    assert not any(thread.is_alive() for thread in port._threads)
    assert fake.close_calls == 1
    assert fake.cancel_read_calls >= 1
    assert fake.cancel_write_calls >= 1
    assert port.pending == 0
    for task in (reading, drain, written):
        with pytest.raises(PortError) as info:
            await asyncio.wait_for(task, WAIT_S)
        assert (info.value.kind, info.value.detail) == ("io", "closed")
    with pytest.raises(PortError):
        port.write(b"y")
    with pytest.raises(PortError):
        await port.read()
    with pytest.raises(PortError):
        await port.drain_below(1)
    with pytest.raises(PortError):
        await port.wait_written(1)
    with pytest.raises(PortError):
        port.set_exclusive()

    fake.release_writes()
    fake.feed(b"late")
    await asyncio.sleep(0.05)
    assert fake.received == b""


async def test_close_gives_up_on_a_stuck_thread(fake: FakeBlockingPort) -> None:
    """A driver that ignores the cancel: `close` returns after about a second, logs the stuck
    thread and still closes the port."""
    loop = asyncio.get_running_loop()
    port = ThreadedSerialPort(fake, loop)
    fake.ignore_cancel()
    fake.hold_writes()
    port.write(b"stuck")
    await wait_until(lambda: fake.blocked_writes == 1)

    with structlog.testing.capture_logs() as logs:
        started = time.monotonic()
        port.close()
        elapsed = time.monotonic() - started
    assert serial_bridge.JOIN_TIMEOUT_S <= elapsed < serial_bridge.JOIN_TIMEOUT_S + 0.5
    assert fake.close_calls == 1
    stuck = [entry for entry in logs if entry["event"] == "serial_bridge_threads_stuck"]
    assert len(stuck) == 1
    assert "zerknij-serial-write" in stuck[0]["threads"]

    fake.unblock()
    for thread in port._threads:
        thread.join(WAIT_S)
        assert not thread.is_alive()


async def test_set_exclusive_does_nothing(
    fake: FakeBlockingPort, bridge: ThreadedSerialPort
) -> None:
    bridge.set_exclusive()  # COM ports are exclusive by nature
    bridge.write(b"still")
    await asyncio.wait_for(bridge.wait_written(bridge.end_mark), WAIT_S)
    assert fake.received == b"still"


async def test_read_error_fails_waiters_with_port_error(
    fake: FakeBlockingPort, bridge: ThreadedSerialPort
) -> None:
    reading = asyncio.create_task(bridge.read())
    fake.hold_writes()
    bridge.write(b"frame")
    drain = asyncio.create_task(bridge.drain_below(1))
    written = asyncio.create_task(bridge.wait_written(bridge.end_mark))
    await wait_until(lambda: fake.blocked_reads == 1 and fake.blocked_writes == 1)

    fake.fail_read(FakeWinError(1167))
    for task in (reading, drain, written):
        with pytest.raises(PortError) as info:
            await asyncio.wait_for(task, WAIT_S)
        assert (info.value.kind, info.value.detail) == ("gone", "ERROR_DEVICE_NOT_CONNECTED")

    # The next call of every kind gets the same error.
    with pytest.raises(PortError) as next_write:
        bridge.write(b"more")
    assert next_write.value.kind == "gone"
    with pytest.raises(PortError) as next_read:
        await bridge.read()
    assert next_read.value.kind == "gone"
    with pytest.raises(PortError):
        await bridge.drain_below(1)
    with pytest.raises(PortError):
        await bridge.wait_written(0)
    with pytest.raises(PortError):
        bridge.set_exclusive()
    # `aclose` after an error closes at once.
    await asyncio.wait_for(bridge.aclose(WAIT_S), WAIT_S)
    assert fake.close_calls == 1
    assert not any(thread.is_alive() for thread in bridge._threads)


async def test_write_error_maps_to_gone(fake: FakeBlockingPort, bridge: ThreadedSerialPort) -> None:
    reading = asyncio.create_task(bridge.read())
    fake.fail_write(FakeWinError(31))
    bridge.write(b"lost")
    with pytest.raises(PortError) as drained:
        await asyncio.wait_for(bridge.drain_below(1), WAIT_S)
    assert (drained.value.kind, drained.value.detail) == ("gone", "ERROR_GEN_FAILURE")
    with pytest.raises(PortError) as read:
        await asyncio.wait_for(reading, WAIT_S)
    assert read.value.kind == "gone"
    with pytest.raises(PortError) as again:
        bridge.write(b"more")
    assert again.value.kind == "gone"


async def test_error_reaches_the_next_call_before_the_loop_callback(
    fake: FakeBlockingPort, bridge: ThreadedSerialPort
) -> None:
    """A thread's error is visible to the very next call, even when the loop has not yet run the
    callback that reports it."""
    fake.fail_write(FakeWinError(1167))
    bridge.write(b"lost")
    _spin_until(lambda: bridge._thread_error is not None)  # no `await`: no loop callback runs
    with pytest.raises(PortError) as info:
        bridge.write(b"more")
    assert info.value.kind == "gone"


async def test_other_errors_are_io_and_logged_without_content(
    fake: FakeBlockingPort, bridge: ThreadedSerialPort
) -> None:
    reading = asyncio.create_task(bridge.read())
    with structlog.testing.capture_logs() as logs:
        fake.fail_read(ValueError("secret board data"))
        with pytest.raises(PortError) as info:
            await asyncio.wait_for(reading, WAIT_S)
    assert (info.value.kind, info.value.detail) == ("io", "reader")
    assert logs == [
        {
            "event": "serial_bridge_thread_failed",
            "log_level": "error",
            "thread": "reader",
            "error": "ValueError",
        }
    ]
    assert "secret" not in repr(logs)


async def test_oserror_without_winerror_is_io(
    fake: FakeBlockingPort, bridge: ThreadedSerialPort
) -> None:
    fake.fail_write(OSError("write failed"))
    bridge.write(b"x")
    with pytest.raises(PortError) as info:
        await asyncio.wait_for(bridge.drain_below(1), WAIT_S)
    assert (info.value.kind, info.value.detail) == ("io", None)


async def test_last_progress_updates(fake: FakeBlockingPort, bridge: ThreadedSerialPort) -> None:
    start = bridge.last_progress
    await asyncio.sleep(0.02)
    fake.hold_writes()
    bridge.write(b"a")
    # A write into an empty buffer starts the countdown from now.
    first = bridge.last_progress
    assert first >= start + 0.015
    await wait_until(lambda: fake.blocked_writes == 1)
    await asyncio.sleep(0.05)
    bridge.write(b"b")  # buffer not empty: no reset
    assert bridge.last_progress == first  # no progress while the board does not receive

    fake.limit_writes(1)
    fake.release_writes()
    await asyncio.wait_for(bridge.drain_below(1), WAIT_S)
    assert bridge.last_progress >= first + 0.045

    progress = bridge.last_progress
    await asyncio.sleep(0.02)
    bridge.write(b"c")
    assert bridge.last_progress >= progress + 0.015


class _RecordingLoop:
    """Loop proxy that records every attribute a thread other than the loop's own looks up."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._owner = threading.get_ident()
        self.foreign: list[str] = []

    def __getattr__(self, name: str) -> Any:
        if threading.get_ident() != self._owner:
            self.foreign.append(name)
        return getattr(self._loop, name)


async def test_threads_use_the_loop_only_through_call_soon_threadsafe(
    fake: FakeBlockingPort,
) -> None:
    loop = _RecordingLoop(asyncio.get_running_loop())
    port = ThreadedSerialPort(fake, loop)  # type: ignore[arg-type]
    try:
        fake.feed(b"in")
        assert await asyncio.wait_for(port.read(), WAIT_S) == b"in"
        port.write(b"out")
        await asyncio.wait_for(port.wait_written(port.end_mark), WAIT_S)
        fake.fail_read(FakeWinError(1167))
        with pytest.raises(PortError):
            await asyncio.wait_for(port.read(), WAIT_S)
    finally:
        port.close()
    assert loop.foreign
    assert set(loop.foreign) == {"call_soon_threadsafe"}
