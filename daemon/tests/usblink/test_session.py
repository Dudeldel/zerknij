"""USB session: `UsbTransport` (fail-closed, wait interruption, limits), privacy, cover art."""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace

import pytest
from structlog.testing import capture_logs

from tests.api.test_transport import StepProbe
from tests.helpers.serial import PtyPair, pty_pair
from tests.helpers.usb_board import FakeBoard
from tests.helpers.wait import wait_until
from tests.usblink.conftest import FAST, SECRET, Mail, UsbRig
from zerknij.platform.linux.serial import SerialPort
from zerknij.platform.serial import PortError
from zerknij.sources.session_logic import SessionStateName
from zerknij.usblink.frames import (
    DEVICE_MAX_PAYLOAD,
    MAX_ART_BYTES,
    MAX_TEXT_BYTES,
    ArtReply,
    FrameDecoder,
    FrameType,
    HelloReply,
    HelloStatus,
    Ping,
    encode_frame,
)
from zerknij.usblink.transport import OUT_BUFFER_MAX, SEND_WAIT_BELOW, OutBuffer, UsbTransport

pytestmark = pytest.mark.linux_only

# --- UsbTransport on the port itself ---


class Ends:
    def __init__(self) -> None:
        self.ends: list[tuple[int | None, str]] = []
        self.errors: list[PortError] = []
        self.active = True


@pytest.fixture
async def port_pair() -> AsyncIterator[tuple[SerialPort, PtyPair]]:
    with pty_pair() as pair:
        port = await SerialPort.open(pair.path)
        try:
            yield port, pair
        finally:
            port.close()


def make_transport(port: SerialPort, ends: Ends) -> UsbTransport:
    return UsbTransport(
        OutBuffer(port),
        active=lambda: ends.active,
        on_end=lambda code, reason: ends.ends.append((code, reason)),
        on_port_error=ends.errors.append,
    )


def frames_from(raw: bytes) -> list[tuple[int, bytes]]:
    decoder = FrameDecoder(DEVICE_MAX_PAYLOAD)
    return [(item.type, item.payload) for item in decoder.feed(raw) if hasattr(item, "type")]


async def test_send_text_writes_frame_before_first_suspension(
    port_pair: tuple[SerialPort, PtyPair],
) -> None:
    port, _pair = port_pair
    ends = Ends()
    usb = make_transport(port, ends)
    port.write(b"\x01" * (SEND_WAIT_BELOW + 50_000))  # board not receiving: `send_text` waits
    before = port.pending
    coro = usb.send_text('{"v":1,"type":"topic"}')
    try:
        coro.send(None)  # one step: up to the first suspension
        assert port.pending > before  # the frame is already in the port buffer
        tail = bytes(port._out[-1])
        assert frames_from(tail) == [(FrameType.TEXT, b'{"v":1,"type":"topic"}')]
    finally:
        coro.close()


async def test_end_interrupts_waiting_send_and_writes_end(
    port_pair: tuple[SerialPort, PtyPair],
) -> None:
    port, _pair = port_pair
    ends = Ends()
    usb = make_transport(port, ends)
    port.write(b"\x01" * (SEND_WAIT_BELOW + 50_000))
    sending = asyncio.create_task(usb.send_text('{"v":1,"type":"topic"}'))
    await asyncio.sleep(0.02)
    assert not sending.done()
    await usb.close(4001)
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(sending, 1.0)
    assert usb.closed and usb.close_code == 4001
    assert ends.ends == [(4001, "stop")]
    assert frames_from(bytes(port._out[-1])) == [(FrameType.END, (4001).to_bytes(2, "little"))]
    with pytest.raises(ConnectionError):
        await usb.send_text("{}")


async def test_port_error_while_waiting_becomes_connection_error(
    port_pair: tuple[SerialPort, PtyPair],
) -> None:
    port, pair = port_pair
    ends = Ends()
    usb = make_transport(port, ends)
    port.write(b"\x01" * (SEND_WAIT_BELOW + 50_000))
    sending = asyncio.create_task(usb.send_text('{"v":1,"type":"topic"}'))
    await asyncio.sleep(0.02)
    pair.close_test_side()  # unplug: EIO on write
    reader = asyncio.ensure_future(port.read())
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(sending, 2.0)
    reader.cancel()
    await asyncio.gather(reader, return_exceptions=True)
    assert ends.errors and ends.ends == [(None, "port_error")]


async def test_too_large_message_skipped_when_active_and_ends_session_when_not(
    port_pair: tuple[SerialPort, PtyPair],
) -> None:
    port, _pair = port_pair
    ends = Ends()
    usb = make_transport(port, ends)
    big = json.dumps({"v": 1, "type": "snapshot", "topics": {"x": "a" * MAX_TEXT_BYTES}})
    with capture_logs() as logs:
        await usb.send_text(big)
        assert port.end_mark == 0
        assert logs[-1]["event"] == "usb_display_message_too_large"
        assert logs[-1]["type"] == "snapshot"
        assert "a" * 10 not in str(logs)
        assert not usb.closed
        ends.active = False
        with pytest.raises(ConnectionError):
            await usb.send_text(big)
    assert ends.ends == [(1009, "message_too_large")]


# --- session on the rig (board on the other side of the pseudo-terminal) ---


async def connected(rig: UsbRig, timing: object = FAST) -> tuple[FakeBoard, object]:
    pair = rig.plug()
    link = rig.link(timing)  # type: ignore[arg-type]
    link.start()
    board = FakeBoard(pair)
    await board.__aenter__()
    await board.hello(7)
    await board.wait_for(lambda: len(board.texts()) >= 2)
    return board, link


async def test_lock_sends_redacted_snapshot_and_no_content_after(rig: UsbRig) -> None:
    board, _link = await connected(rig)
    try:
        assert board.texts()[1]["topics"]["mail"]["data"]["subject"] == SECRET
        rig.session(SessionStateName.LOCKED)
        await board.wait_for(lambda: len(board.texts()) >= 3)
        locked_at = len(board.raw)
        snapshot = board.texts()[2]
        assert snapshot["type"] == "snapshot"
        assert snapshot["topics"]["mail"]["status"] == "redacted"
        rig.store.publish("mail", Mail(subject=SECRET + "-nowy"))
        await asyncio.sleep(0.1)
        assert SECRET.encode() not in board.raw[locked_at:]
    finally:
        await board.__aexit__()


async def test_every_text_frame_written_in_the_step_that_read_session_state(
    rig: UsbRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail-closed: a text frame reaches the port buffer in the same loop step in which
    `ClientConnection.send` read `active`, so a lock handled later cannot overtake it.
    """
    probe = StepProbe(rig.hub, monkeypatch)
    writes: list[tuple[bool, bool]] = []
    original_write = SerialPort.write

    def recording(self: SerialPort, data: bytes) -> None:
        if frames_from(data) and frames_from(data)[0][0] == FrameType.TEXT:
            writes.append((probe.read_active(), probe.same_step()))
        original_write(self, data)

    monkeypatch.setattr(SerialPort, "write", recording)
    board, _link = await connected(rig)
    try:
        rig.store.publish("mail", Mail(subject=SECRET + "-2"))
        await board.wait_for(lambda: len(board.texts()) == 3)
        rig.session(SessionStateName.LOCKED)
        await board.wait_for(lambda: len(board.texts()) == 4)
        assert board.texts()[3]["topics"]["mail"]["status"] == "redacted"
        assert writes == [(True, True)] * 3 + [(False, True)]
    finally:
        await board.__aexit__()


async def test_redacted_snapshot_goes_out_even_with_huge_store(rig: UsbRig) -> None:
    """Note D2d: a snapshot with content > 256 KiB is skipped, one without content always goes."""
    rig.store.publish("mail", Mail(subject=SECRET + "q" * (MAX_TEXT_BYTES + 10)))
    pair = rig.plug()
    link = rig.link()
    with capture_logs() as logs:
        link.start()
        async with FakeBoard(pair) as board:
            await board.hello(1)
            await board.wait_for(lambda: [t["type"] for t in board.texts()] == ["hello"])
            await wait_until(
                lambda: any(e["event"] == "usb_display_message_too_large" for e in logs)
            )
            rig.session(SessionStateName.LOCKED)
            await board.wait_for(lambda: len(board.texts()) == 2)
            assert board.texts()[1]["topics"]["mail"]["status"] == "redacted"
            await asyncio.gather(rig.hub.close_all(), link.close())
            await board.wait_for(lambda: board.ends() == [4001])
            assert board.texts()[-1]["topics"]["mail"]["status"] == "redacted"
            assert SECRET.encode() not in board.raw


# --- cover art ---


async def art_reply(board: FakeBoard, seq: int) -> tuple[int, str, bytes]:
    await board.art_request(seq)
    await board.wait_for(lambda: any(r.seq == seq for r in board.art_replies()))
    reply = next(r for r in board.art_replies() if r.seq == seq)
    return reply.status, reply.content_type, reply.data


async def test_art_statuses(rig: UsbRig) -> None:
    board, _link = await connected(rig)
    try:
        assert await art_reply(board, 1) == (404, "", b"")
        rig.art.url = "https://img.example/a.jpg"
        assert await art_reply(board, 2) == (200, "image/jpeg", b"\xff\xd8\xff")
        rig.art.url = "https://img.example/b.png"
        rig.art.status = 500
        assert await art_reply(board, 3) == (502, "", b"")
        rig.session(SessionStateName.LOCKED)
        requests = rig.art.requests
        assert await art_reply(board, 4) == (423, "", b"")
        assert rig.art.requests == requests  # outside `active` no fetching
    finally:
        await board.__aexit__()


async def test_lock_during_art_download_gives_423(rig: UsbRig) -> None:
    board, _link = await connected(rig)
    try:
        rig.art.url = "https://img.example/a.jpg"
        rig.art.gate = asyncio.Event()
        await board.art_request(9)
        await asyncio.wait_for(rig.art.started.wait(), 2)
        rig.session(SessionStateName.LOCKED)
        await asyncio.sleep(0.02)
        rig.art.gate.set()
        await board.wait_for(lambda: len(board.art_replies()) == 1)
        reply = board.art_replies()[0]
        assert (reply.seq, reply.status, reply.data) == (9, 423, b"")
    finally:
        await board.__aexit__()


async def test_big_art_arrives_whole_while_pulse_keeps_session(rig: UsbRig) -> None:
    timing = replace(FAST, ping_interval_s=0.03, pong_timeout_s=0.12, write_stall_s=0.3)
    board, link = await connected(rig, timing)
    try:
        body = bytes(range(1, 256)) * (MAX_ART_BYTES // 255)
        rig.art.url = "https://img.example/big.jpg"
        rig.art.body = body
        board.read_chunk = 16 * 1024  # slow board: about 0.5 s per cover
        pings = len(board.of_type(FrameType.PING))
        await board.art_request(1)
        await board.wait_for(lambda: len(board.art_replies()) == 1, timeout=10)
        reply = board.art_replies()[0]
        assert (reply.status, reply.content_type) == (200, "image/jpeg")
        assert reply.data == body
        assert board.ends() == []
        assert link.health().state == "connected"  # type: ignore[attr-defined]
        await board.wait_for(lambda: len(board.of_type(FrameType.PING)) > pings + 2)
    finally:
        await board.__aexit__()


async def test_max_size_message_then_control_frames_do_not_overflow(
    port_pair: tuple[SerialPort, PtyPair],
) -> None:
    """Review S1: allowed traffic (the largest message with the queue just under the threshold
    `send_text`, then ping, a cover-art reply and a hello) does not produce a false 1009."""
    port, _pair = port_pair
    ends = Ends()
    usb = make_transport(port, ends)
    port.write(b"\x01" * 64 * 1024)  # the board does not receive: the pseudo-terminal clogs up
    await asyncio.sleep(0.05)
    port.write(b"\x01" * (SEND_WAIT_BELOW - 1 - port.pending))
    assert port.pending == SEND_WAIT_BELOW - 1
    message = json.dumps({"v": 1, "type": "topic", "x": "a" * (MAX_TEXT_BYTES - 64)})
    assert MAX_TEXT_BYTES - 200 < len(message) <= MAX_TEXT_BYTES
    sending = asyncio.create_task(usb.send_text(message))
    await asyncio.sleep(0.02)
    assert not sending.done()
    assert port.pending > OUT_BUFFER_MAX  # queue over the limit, but with a frame being sent
    controls = [
        encode_frame(FrameType.PING, Ping(1).pack()),
        encode_frame(FrameType.ART_REPLY, ArtReply(1, 404, "", b"").pack()),
        encode_frame(FrameType.HELLO_REPLY, HelloReply(HelloStatus.OK, 7).pack()),
    ]
    for frame in controls:
        usb.write(frame)
    assert ends.ends == []
    assert not usb.closed
    sending.cancel()
    await asyncio.gather(sending, return_exceptions=True)


async def test_flood_of_control_frames_still_overflows(
    port_pair: tuple[SerialPort, PtyPair],
) -> None:
    port, _pair = port_pair
    ends = Ends()
    usb = make_transport(port, ends)
    frame = encode_frame(FrameType.ART_REPLY, ArtReply(1, 404, "", b"").pack())
    with pytest.raises(ConnectionError):
        for _ in range(OUT_BUFFER_MAX // len(frame) + 10):
            usb.write(frame)
    assert ends.ends == [(1009, "overflow")]


async def test_art_error_after_lock_gives_423(rig: UsbRig) -> None:
    """Review D2: a fetch error (502) finished after the lock goes out as 423."""
    board, _link = await connected(rig)
    try:
        rig.art.url = "https://img.example/a.jpg"
        rig.art.status = 500
        rig.art.gate = asyncio.Event()
        await board.art_request(11)
        await asyncio.wait_for(rig.art.started.wait(), 2)
        rig.session(SessionStateName.LOCKED)
        await asyncio.sleep(0.02)
        rig.art.gate.set()
        await board.wait_for(lambda: len(board.art_replies()) == 1)
        reply = board.art_replies()[0]
        assert (reply.seq, reply.status, reply.content_type, reply.data) == (11, 423, "", b"")
    finally:
        await board.__aexit__()
