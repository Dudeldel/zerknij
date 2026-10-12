"""Display board stand-in on the test side of the pseudo-terminal pair (frames via `frames.py`).

`FakeBoard` reads bytes from the daemon in the background, decodes frames with the ESP limit and
(by default) answers `pong` to every `ping`. Writing is asynchronous: with a full pseudo-terminal
it waits in the event loop so that the daemon in the same process can read.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from tests.helpers.serial import PtyPair
from zerknij.usblink.frames import (
    DEVICE_MAX_PAYLOAD,
    ArtReply,
    ArtRequest,
    End,
    Frame,
    FrameDecoder,
    FrameError,
    FrameType,
    HelloDevice,
    HelloReply,
    Ping,
    Pong,
    encode_frame,
)


class FakeBoard:
    def __init__(self, pair: PtyPair, *, auto_pong: bool = True) -> None:
        self.pair = pair
        self.auto_pong = auto_pong
        self.reading = True
        self.read_chunk = 64 * 1024  # bytes per step (slow board: fewer)
        self.raw = bytearray()  # all received bytes
        self.frames: list[Frame] = []
        self.errors: list[FrameError] = []
        self._decoder = FrameDecoder(DEVICE_MAX_PAYLOAD)
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> FakeBoard:
        self._task = asyncio.create_task(self._read_loop())
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _read_loop(self) -> None:
        while True:
            if self.reading:
                try:
                    data = os.read(self.pair.fd, self.read_chunk)
                except (BlockingIOError, OSError):
                    data = b""
                if data:
                    self.raw += data
                    for item in self._decoder.feed(data):
                        if isinstance(item, FrameError):
                            self.errors.append(item)
                            continue
                        self.frames.append(item)
                        if item.type == FrameType.PING and self.auto_pong:
                            ping = Ping.unpack(item.payload)
                            assert ping is not None
                            await self.send(FrameType.PONG, Pong(ping.seq).pack())
                    continue
            await asyncio.sleep(0.002)

    # --- write ---

    async def write(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            try:
                written = os.write(self.pair.fd, view)
            except BlockingIOError:
                await asyncio.sleep(0.002)
                continue
            view = view[written:]

    async def send(self, frame_type: int, payload: bytes) -> None:
        await self.write(encode_frame(frame_type, payload))

    async def hello(self, attempt: int = 7, firmware: str = "0.1.0", version: int = 1) -> None:
        await self.write(
            b"\x00" + encode_frame(FrameType.HELLO_DEVICE, _hello(version, attempt, firmware))
        )

    async def send_text(self, message: dict[str, Any]) -> None:
        await self.send(FrameType.TEXT, json.dumps(message).encode())

    async def art_request(self, seq: int) -> None:
        await self.send(FrameType.ART_REQUEST, ArtRequest(seq).pack())

    # --- read ---

    def of_type(self, frame_type: int) -> list[Frame]:
        return [frame for frame in self.frames if frame.type == frame_type]

    def texts(self) -> list[dict[str, Any]]:
        return [json.loads(frame.payload) for frame in self.of_type(FrameType.TEXT)]

    def replies(self) -> list[HelloReply]:
        return [_unpack(HelloReply, frame) for frame in self.of_type(FrameType.HELLO_REPLY)]

    def ends(self) -> list[int]:
        return [_unpack(End, frame).code for frame in self.of_type(FrameType.END)]

    def art_replies(self) -> list[ArtReply]:
        return [_unpack(ArtReply, frame) for frame in self.of_type(FrameType.ART_REPLY)]

    async def wait_for(self, predicate: Any, timeout: float = 3.0) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not predicate():
            if loop.time() > deadline:
                raise AssertionError(f"Board condition not met within {timeout} s")
            await asyncio.sleep(0.003)


def _hello(version: int, attempt: int, firmware: str) -> bytes:
    if version == 1 and firmware.isascii() and firmware.isprintable() and 1 <= len(firmware) <= 32:
        return HelloDevice(version, attempt, firmware).pack()
    # Layout by hand: `pack` rejects a bad firmware version.
    return b"DSKS" + bytes((version,)) + attempt.to_bytes(4, "little") + firmware.encode("latin-1")


def _unpack[T](cls: Any, frame: Frame) -> Any:
    value = cls.unpack(frame.payload)
    assert value is not None, f"bad frame layout {frame.type:#x}"
    return value
