"""`UsbDisplayLink`: discovery, handshake, refusals, retries, pulse, write, `health`."""

import asyncio
import errno
import os
from dataclasses import replace
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from tests.helpers.usb_board import FakeBoard
from tests.helpers.wait import wait_until
from tests.usblink.conftest import FAST, SECRET, Mail, UsbRig
from zerknij.api import clients, server
from zerknij.platform.linux.serial import SerialPort
from zerknij.usblink import transport
from zerknij.usblink.frames import FrameType, HelloStatus, encode_frame
from zerknij.usblink.session import UsbSession

pytestmark = pytest.mark.linux_only


def count_opens(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    opened: list[Path] = []
    original = SerialPort.open.__func__  # type: ignore[attr-defined]

    async def recording(cls: type[SerialPort], path: Path) -> SerialPort:
        opened.append(path)
        port: SerialPort = await original(cls, path)
        return port

    monkeypatch.setattr(SerialPort, "open", classmethod(recording))
    return opened


def types(board: FakeBoard) -> list[str]:
    return [message["type"] for message in board.texts()]


def bad_frame() -> bytes:
    frame = bytearray(encode_frame(FrameType.PONG, b"\x01\x00\x00\x00"))
    frame[-2] ^= 0x01  # bad CRC
    return bytes(frame)


async def connect(rig: UsbRig, board: FakeBoard, attempt: int = 7) -> None:
    await board.hello(attempt)
    await board.wait_for(lambda: types(board)[:2] == ["hello", "snapshot"])


async def test_handshake_hello_and_snapshot_without_bytes_before(rig: UsbRig) -> None:
    pair = rig.plug()
    link = rig.link()
    link.start()
    async with FakeBoard(pair) as board:
        await wait_until(lambda: len(link._boards) == 1)
        # Garbage, corrupt frames, other frame types, hello without a marker: no response.
        await board.write(b"ESP-ROM:esp32s3\r\n\x00garbage\x00")
        await board.write(bad_frame())
        await board.send(FrameType.TEXT, b'{"v":1,"type":"subscribe","topics":[]}')
        await board.send(FrameType.HELLO_DEVICE, b"XXXX\x01\x07\x00\x00\x000.1.0")
        await asyncio.sleep(0.08)
        assert board.raw == b""
        await connect(rig, board)
        assert board.replies()[0].status == HelloStatus.OK
        assert board.replies()[0].attempt == 7
        assert board.frames[0].type == FrameType.HELLO_REPLY
        assert SECRET in board.texts()[1]["topics"]["mail"]["data"]["subject"]
        health = link.health()
        assert health.state == "connected"
        assert health.port == str(rig.sysfs.dev_root / "ttyACM0")
        assert health.firmware == "0.1.0"
        assert health.since == rig.clock.now()
        assert health.problem is None


async def test_no_handshake_retries_then_ignores_until_replug(
    rig: UsbRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = count_opens(monkeypatch)
    pair = rig.plug()
    timing = replace(FAST, handshake_timeout_s=0.04, probe_retry_s=(0.02, 0.03, 0.04, 0.05))
    link = rig.link(timing)
    with capture_logs() as logs:
        link.start()
        async with FakeBoard(pair) as board:
            await board.write(b"\x00not a board\x00" * 3)
            await wait_until(lambda: len(opened) == 5, timeout=3)
            await asyncio.sleep(0.4)  # after the fifth attempt the port is ignored
            assert len(opened) == 5
            assert board.raw == b""
            failures = [e for e in logs if e["event"] == "usb_display_handshake_failed"]
            assert [e["reason"] for e in failures] == ["timeout"] * 5
            assert link.health().state == "searching"
            rig.sysfs.set_devnum("1-2", 9)  # new plug-in: new `device_key`
            await wait_until(lambda: len(opened) == 6)
            assert board.raw == b""


async def test_second_board_busy_then_connects_after_first_disconnects(rig: UsbRig) -> None:
    pair_a = rig.plug("ttyACM0", devnum=2, usb_path="1-2")
    pair_b = rig.plug("ttyACM1", devnum=3, usb_path="1-3")
    link = rig.link()
    link.start()
    async with FakeBoard(pair_a) as board_a, FakeBoard(pair_b) as board_b:
        await connect(rig, board_a, attempt=1)
        await board_b.hello(attempt=2)
        await board_b.wait_for(lambda: len(board_b.replies()) == 1)
        assert board_b.replies()[0].status == HelloStatus.BUSY
        assert board_b.replies()[0].attempt == 2
        assert board_b.texts() == []
        await wait_until(lambda: len(link._boards) == 1)  # the second board's port is closed

        rig.sysfs.remove("ttyACM0")
        pair_a.close_test_side()

        async def keep_greeting() -> None:
            while True:
                await board_b.hello(attempt=3)
                await asyncio.sleep(0.03)

        greeting = asyncio.create_task(keep_greeting())
        try:
            await board_b.wait_for(lambda: types(board_b)[:2] == ["hello", "snapshot"])
        finally:
            greeting.cancel()
        assert link.health().port == str(rig.sysfs.dev_root / "ttyACM1")


async def test_wrong_version_refused_and_reported(rig: UsbRig) -> None:
    pair = rig.plug()
    link = rig.link()
    with capture_logs() as logs:
        link.start()
        async with FakeBoard(pair) as board:
            await board.hello(attempt=5, version=2)
            await board.wait_for(lambda: len(board.replies()) == 1)
            assert (board.replies()[0].status, board.replies()[0].attempt) == (
                HelloStatus.VERSION,
                5,
            )
            await wait_until(lambda: not link._boards)
            assert link.health().problem == "version"
            assert link.health().state == "searching"
            reasons = [e["reason"] for e in logs if e["event"] == "usb_display_handshake_failed"]
            assert reasons == ["version"]
            await wait_until(lambda: len(link._boards) == 1)  # the next attempt
            await connect(rig, board, attempt=6)
            assert link.health().problem is None


async def test_duplicate_hello_keeps_session_and_new_attempt_restarts(rig: UsbRig) -> None:
    pair = rig.plug()
    link = rig.link()
    link.start()
    async with FakeBoard(pair) as board:
        await connect(rig, board, attempt=7)
        await board.hello(attempt=7)
        await board.wait_for(lambda: len(board.replies()) == 2)
        await asyncio.sleep(0.05)
        assert types(board) == ["hello", "snapshot"]
        assert len(rig.hub._connections) == 1
        await board.hello(attempt=8)
        await board.wait_for(lambda: types(board) == ["hello", "snapshot"] * 2)
        assert [r.attempt for r in board.replies()] == [7, 7, 8]
        assert board.ends() == []  # a new attempt ends the session without `end`
        await wait_until(lambda: len(rig.hub._connections) == 1)


async def test_pulse_keeps_session_and_missing_pong_ends_it(rig: UsbRig) -> None:
    pair = rig.plug()
    link = rig.link()
    with capture_logs() as logs:
        link.start()
        async with FakeBoard(pair) as board:
            await connect(rig, board)
            await asyncio.sleep(0.4)  # a multiple of `pong_timeout_s`
            assert len(board.of_type(FrameType.PING)) >= 4
            assert board.ends() == []
            assert link.health().state == "connected"

            board.auto_pong = False
            await board.wait_for(lambda: board.ends() == [1006])
            await wait_until(lambda: link.health().state == "searching")
            assert len(link._boards) == 1  # the port stays open
            ended = [e for e in logs if e["event"] == "usb_display_session_ended"]
            assert (ended[-1]["code"], ended[-1]["reason"]) == (1006, "no_pong")

            board.auto_pong = True
            await connect_again(board, attempt=9)
            assert link.health().state == "connected"


async def connect_again(board: FakeBoard, attempt: int) -> None:
    before = types(board).count("snapshot")
    await board.hello(attempt)
    await board.wait_for(lambda: types(board).count("snapshot") == before + 1)


async def test_board_that_does_not_read_ends_session(rig: UsbRig) -> None:
    pair = rig.plug()
    link = rig.link()
    with capture_logs() as logs:
        link.start()
        async with FakeBoard(pair) as board:
            await connect(rig, board)
            board.reading = False
            for index in range(6):  # more than the pseudo-terminal holds
                rig.store.publish("mail", Mail(subject="x" * 20_000 + str(index)))
            await wait_until(lambda: link.health().state == "searching")
            ended = [e for e in logs if e["event"] == "usb_display_session_ended"]
            assert (ended[0]["code"], ended[0]["reason"]) in (
                (1006, "write_stall"),
                (1006, "no_pong"),
            )
            await wait_until(lambda: not rig.hub._connections)


async def test_flooding_board_overflows_buffer(
    rig: UsbRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport, "OUT_BUFFER_MAX", 4096)
    pair = rig.plug()
    link = rig.link(replace(FAST, write_stall_s=5.0, pong_timeout_s=5.0))
    with capture_logs() as logs:
        link.start()
        async with FakeBoard(pair) as board:
            await connect(rig, board)
            board.reading = False
            await asyncio.sleep(0.02)
            flood = asyncio.create_task(
                board.write(
                    b"".join(
                        encode_frame(FrameType.ART_REQUEST, seq.to_bytes(4, "little"))
                        for seq in range(4000)
                    )
                )
            )
            try:
                await wait_until(lambda: link.health().state == "searching", timeout=5)
            finally:
                flood.cancel()
            ended = [e for e in logs if e["event"] == "usb_display_session_ended"]
            assert (ended[0]["code"], ended[0]["reason"]) == (1009, "overflow")


async def test_bad_frames_end_session_at_limit(rig: UsbRig) -> None:
    pair = rig.plug()
    link = rig.link()
    link.start()
    async with FakeBoard(pair) as board:
        await connect(rig, board)
        await board.write(bad_frame() * 4)
        await asyncio.sleep(0.1)
        assert board.ends() == []
        assert link.health().state == "connected"
        await board.write(bad_frame())
        await board.wait_for(lambda: board.ends() == [1002])
        await wait_until(lambda: link.health().state == "searching")


async def test_unplugged_device_returns_to_searching(rig: UsbRig) -> None:
    pair = rig.plug()
    link = rig.link()
    with capture_logs() as logs:
        link.start()
        async with FakeBoard(pair) as board:
            await connect(rig, board)
        pair.close_test_side()
        rig.sysfs.remove("ttyACM0")
        await wait_until(lambda: link.health().state == "searching")
        await wait_until(lambda: not link._boards)
        errors = [e for e in logs if e["event"] == "usb_display_port_error"]
        assert errors and errors[0]["kind"] == "gone"
        assert errors[0]["port"] == str(rig.sysfs.dev_root / "ttyACM0")


async def test_port_without_permission_reported_until_open(rig: UsbRig) -> None:
    if os.geteuid() == 0:
        pytest.skip("root opens the port without permissions")
    pair = rig.plug()
    pair.path.chmod(0o000)
    link = rig.link()
    try:
        with capture_logs() as logs:
            link.start()
            await wait_until(lambda: link.health().problem == "permission")
            await asyncio.sleep(0.1)
            errors = [e for e in logs if e["event"] == "usb_display_port_error"]
            assert [e["kind"] for e in errors] == ["permission"]  # logged once per kind
    finally:
        pair.path.chmod(0o620)
    await wait_until(lambda: link.health().problem is None)
    async with FakeBoard(pair) as board:
        await connect(rig, board)


async def test_firmware_with_bad_characters_is_not_a_handshake(rig: UsbRig) -> None:
    pair = rig.plug()
    link = rig.link()
    with capture_logs() as logs:
        link.start()
        async with FakeBoard(pair) as board:
            await wait_until(lambda: len(link._boards) == 1)
            await board.hello(attempt=1, firmware="0.1\x07\x1b[2J")
            await wait_until(
                lambda: any(e["event"] == "usb_display_handshake_failed" for e in logs)
            )
            assert board.raw == b""
            assert link.health().state == "searching"


async def test_stop_sends_redacted_snapshot_then_end_within_budget(rig: UsbRig) -> None:
    pair = rig.plug()
    link = rig.link()
    link.start()
    async with FakeBoard(pair) as board:
        await connect(rig, board)
        loop = asyncio.get_running_loop()
        started = loop.time()
        await asyncio.gather(rig.hub.close_all(), link.close())
        assert loop.time() - started < server.STOP_MAX_S
        await board.wait_for(lambda: board.ends() == [4001])
        last_text = board.of_type(FrameType.TEXT)[-1]
        assert board.frames.index(last_text) == len(board.frames) - 2
        snapshot = board.texts()[-1]
        assert snapshot["type"] == "snapshot"
        assert snapshot["topics"]["mail"]["status"] == "redacted"
        assert SECRET not in last_text.payload.decode()


async def test_stop_with_board_blocking_send_lock_still_ends_session(
    rig: UsbRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Note D2a: `send` waits for the buffer under the send lock, `close_all` gives up at the limit.

    The link still appends a content-free snapshot and `end(4001)`, and a board that starts
    receiving again during the stop gets them; the stop fits within the budget.
    """
    monkeypatch.setattr(clients, "CLOSE_ALL_TIMEOUT_S", 0.1)
    pair = rig.plug()
    link = rig.link(replace(FAST, close_flush_s=1.0, write_stall_s=5.0, pong_timeout_s=5.0))
    link.start()
    async with FakeBoard(pair) as board:
        await connect(rig, board)
        board.reading = False
        big = "y" * 200_000
        rig.store.publish("mail", Mail(subject=big + "1"))
        await asyncio.sleep(0.02)
        rig.store.publish("mail", Mail(subject=big + "2"))  # waits for the buffer under the lock
        await asyncio.sleep(0.05)
        connection = next(iter(rig.hub._connections))
        assert connection._send_lock.locked()

        loop = asyncio.get_running_loop()
        started = loop.time()
        stopping = asyncio.gather(rig.hub.close_all(), link.close())
        await asyncio.sleep(0.3)  # `close_all` has already given up
        board.reading = True
        await stopping
        assert loop.time() - started < server.STOP_MAX_S
        await board.wait_for(lambda: board.ends() == [4001])
        assert board.texts()[-1]["type"] == "snapshot"
        assert board.texts()[-1]["topics"]["mail"]["status"] == "redacted"


async def test_stop_with_board_that_never_reads_is_bounded(rig: UsbRig) -> None:
    pair = rig.plug()
    link = rig.link(replace(FAST, close_flush_s=1.0, write_stall_s=5.0, pong_timeout_s=5.0))
    link.start()
    async with FakeBoard(pair) as board:
        await connect(rig, board)
        board.reading = False
        rig.store.publish("mail", Mail(subject="z" * 200_000))
        rig.store.publish("mail", Mail(subject="z" * 200_001))
        await asyncio.sleep(0.05)
        loop = asyncio.get_running_loop()
        started = loop.time()
        await asyncio.gather(rig.hub.close_all(), link.close())
        assert loop.time() - started < server.STOP_MAX_S
        assert not link._boards


async def test_reader_failure_closes_port_and_board_reconnects(
    rig: UsbRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review S2: an unexpected exception in the reader does not leave the port open forever."""
    failures = [RuntimeError("treść-ramki")]
    original = UsbSession.deliver_text

    async def failing(self: UsbSession, payload: bytes) -> None:
        if failures:
            raise failures.pop()
        await original(self, payload)

    monkeypatch.setattr(UsbSession, "deliver_text", failing)
    pair = rig.plug()
    link = rig.link()
    with capture_logs() as logs:
        link.start()
        async with FakeBoard(pair) as board:
            await connect(rig, board, attempt=1)
            await board.send_text({"v": 1, "type": "subscribe", "topics": []})
            await wait_until(lambda: link.health().state == "searching")
            failed = [e for e in logs if e["event"] == "usb_display_reader_failed"]
            assert failed == [
                {
                    "event": "usb_display_reader_failed",
                    "error": "RuntimeError",
                    "port": failed[0]["port"],
                    "log_level": "error",
                }
            ]
            assert "treść-ramki" not in str(logs)

            async def keep_greeting() -> None:
                while True:
                    await board.hello(attempt=2)
                    await asyncio.sleep(0.03)

            greeting = asyncio.create_task(keep_greeting())
            try:
                await wait_until(lambda: link.health().state == "connected", timeout=3)
            finally:
                greeting.cancel()


async def test_port_exclusive_only_after_handshake(rig: UsbRig) -> None:
    """Review D1: `TIOCEXCL` only after `hello_reply(ok)`."""
    if os.geteuid() == 0:
        pytest.skip("root bypasses TIOCEXCL")
    pair = rig.plug()
    link = rig.link()
    link.start()
    async with FakeBoard(pair) as board:
        await wait_until(lambda: len(link._boards) == 1)
        other = os.open(pair.path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        os.close(other)
        await connect(rig, board)
        with pytest.raises(OSError) as raised:
            os.open(pair.path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        assert raised.value.errno == errno.EBUSY


async def test_permission_problem_reports_port(rig: UsbRig) -> None:
    """Review D3: with `permission` the `port` field points at the port without access."""
    if os.geteuid() == 0:
        pytest.skip("root opens the port without permissions")
    pair = rig.plug()
    pair.path.chmod(0o000)
    link = rig.link()
    try:
        link.start()
        await wait_until(lambda: link.health().problem == "permission")
        health = link.health()
        assert (health.state, health.port) == ("searching", str(rig.sysfs.dev_root / "ttyACM0"))
    finally:
        pair.path.chmod(0o620)
    await wait_until(lambda: link.health().problem is None)
    assert link.health().port is None


async def test_io_open_errors_follow_retry_schedule(
    rig: UsbRig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Review N1: an `io` error on open (after the kernel open) counts toward retries."""
    opened = count_opens(monkeypatch)
    not_a_tty = tmp_path / "not-a-tty"
    not_a_tty.write_bytes(b"")
    rig.sysfs.add_device("ttyACM0", target=not_a_tty)
    link = rig.link(replace(FAST, probe_retry_s=(0.02, 0.03, 0.04, 0.05)))
    with capture_logs() as logs:
        link.start()
        await wait_until(lambda: len(opened) == 5, timeout=3)
        await asyncio.sleep(0.4)
        assert len(opened) == 5
        kinds = [e["kind"] for e in logs if e["event"] == "usb_display_port_error"]
        assert kinds == ["io"]
