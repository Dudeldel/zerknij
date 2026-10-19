"""A stand-in for the Codex daemon: an aiohttp WebSocket server on a Unix socket (task D4).

`short_codex_home()` makes a Codex home in a short temporary directory, because a Unix socket
path must fit in 108 bytes and pytest's `tmp_path` may not. `FakeCodexDaemon` listens on
`<home>/app-server-control/app-server-control.sock`, records every text message it receives
(parsed JSON, or the raw text), answers `initialize` as the handshake mode says, and can send
notifications, server requests and garbage, stall (stop reading) and drop the connection.
"""

import asyncio
import json
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

from aiohttp import WSMsgType, web

SOCKET_DIR = "app-server-control"
SOCKET_NAME = "app-server-control.sock"
INITIALIZE_RESULT = {
    "userAgent": "codex_cli_rs/0.163.0",
    "codexHome": "/home/user/.codex",
    "platformFamily": "unix",
    "platformOs": "linux",
}

Handshake = Literal["ok", "error", "silent"]


@contextmanager
def short_codex_home() -> Iterator[Path]:
    home = Path(tempfile.mkdtemp(prefix="zkc"))
    try:
        yield home
    finally:
        shutil.rmtree(home, ignore_errors=True)


def socket_path(codex_home: Path) -> Path:
    return codex_home / SOCKET_DIR / SOCKET_NAME


class FakeCodexDaemon:
    def __init__(
        self,
        codex_home: Path,
        *,
        handshake: Handshake = "ok",
        request_before_response: bool = False,
    ) -> None:
        self.socket = socket_path(codex_home)
        self.handshake: Handshake = handshake
        # Sends a server request with the initialize request's id before the response, then
        # notes what the client sent while waiting (`received_before_response`).
        self.request_before_response = request_before_response
        self.received: list[Any] = []
        self.received_before_response: list[Any] | None = None
        self.connections = 0
        self.closed_connections = 0
        self.initialized = asyncio.Event()  # set when `initialized` arrives
        self._runner: web.AppRunner | None = None
        self._ws: web.WebSocketResponse | None = None
        self._request: web.Request | None = None
        self._stalled = asyncio.Event()

    async def start(self) -> None:
        self.socket.parent.mkdir(parents=True, exist_ok=True)
        app = web.Application()
        app.router.add_get("/", self._handle)
        self._runner = web.AppRunner(app, handler_cancellation=True, shutdown_timeout=1.0)
        await self._runner.setup()
        await web.UnixSite(self._runner, str(self.socket)).start()

    async def stop(self) -> None:
        """Closes the client's connection with a close frame, as a stopping daemon would."""
        if self._ws is not None and not self._stalled.is_set():
            await self._ws.close()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
        self.socket.unlink(missing_ok=True)

    async def __aenter__(self) -> "FakeCodexDaemon":
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.stop()

    async def _handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=0)
        await ws.prepare(request)
        self.connections += 1
        self.initialized.clear()
        self._ws, self._request = ws, request
        try:
            while not ws.closed:
                receive = asyncio.ensure_future(ws.receive())
                stall = asyncio.ensure_future(self._stalled.wait())
                done, _ = await asyncio.wait({receive, stall}, return_when=asyncio.FIRST_COMPLETED)
                if stall in done:
                    receive.cancel()
                    await asyncio.Event().wait()  # never reads again (cancelled at cleanup)
                stall.cancel()
                message = receive.result()
                if message.type != WSMsgType.TEXT:
                    if message.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.ERROR):
                        break
                    continue
                await self._on_text(ws, message.data)
        finally:
            self.closed_connections += 1
            self._ws = self._request = None
        return ws

    async def _on_text(self, ws: web.WebSocketResponse, text: str) -> None:
        try:
            parsed: Any = json.loads(text)
        except ValueError:
            parsed = text
        self.received.append(parsed)
        if not isinstance(parsed, dict):
            return
        if parsed.get("method") == "initialized":
            self.initialized.set()
        if parsed.get("method") != "initialize" or self.handshake == "silent":
            return
        if self.handshake == "error":
            await ws.send_json({"id": parsed.get("id"), "error": {"code": -32600, "message": "x"}})
            return
        # A broadcast may come before the response: the client must match the id.
        if self.request_before_response:
            request = {"id": parsed.get("id"), "method": "item/tool/requestUserInput"}
            await ws.send_json({**request, "params": {}})
            await asyncio.sleep(0.05)
            self.received_before_response = list(self.received)
        await ws.send_json({"method": "remoteControl/status/changed", "params": {"status": "x"}})
        await ws.send_json({"id": parsed.get("id"), "result": INITIALIZE_RESULT})

    async def wait_connected(self, timeout: float = 5.0) -> None:
        """Until the client has finished the handshake (`initialized` received)."""
        await asyncio.wait_for(self.initialized.wait(), timeout)

    def _current(self) -> web.WebSocketResponse:
        assert self._ws is not None, "no client connected"
        return self._ws

    async def send(self, message: Any) -> None:
        await self._current().send_json(message)

    async def send_text(self, text: str) -> None:
        await self._current().send_str(text)

    async def send_bytes(self, data: bytes) -> None:
        await self._current().send_bytes(data)

    async def status(self, thread_id: str, type_: str, flags: list[str] | None = None) -> None:
        status: dict[str, Any] = {"type": type_}
        if flags is not None:
            status["activeFlags"] = flags
        await self.send(
            {
                "method": "thread/status/changed",
                "params": {"threadId": thread_id, "status": status},
                "emittedAtMs": 1,
            }
        )

    def stall(self) -> None:
        """Stops reading: a close frame from the client is never answered."""
        self._stalled.set()

    def drop(self, partial_frame: bool = False) -> None:
        """Drops the connection without a close frame, optionally mid-frame (a text frame header
        announcing 100 bytes, followed by fewer)."""
        assert self._request is not None and self._request.transport is not None
        transport = self._request.transport
        if partial_frame:
            transport.write(b"\x81\x64" + b'{"method": "thread/status/changed"')
        transport.abort()
