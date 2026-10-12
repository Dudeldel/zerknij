"""Extension stand-in on the daemon side and a test hub (foundation task 1, M4, M5)."""

import json
from typing import Any

import aiohttp
from aiohttp import web

from zerknij.core.clock import Clock
from zerknij.hubs.base import ExtensionHub


async def next_json(ws: aiohttp.ClientWebSocketResponse, *, timeout: float = 2.0) -> dict[str, Any]:
    """Next frame from the daemon as JSON; a non-text one fails the test."""
    message = await ws.receive(timeout=timeout)
    assert message.type == aiohttp.WSMsgType.TEXT, f"Expected text, got {message.type!r}"
    data = json.loads(message.data)
    assert isinstance(data, dict)
    return data


async def connect_extension(
    session: aiohttp.ClientSession,
    base_url: str,
    name: str,
    *,
    token: str,
    version: str = "0.1.0",
) -> tuple[aiohttp.ClientWebSocketResponse, dict[str, Any]]:
    """Connects to `/ext/{name}`, sends `hello` and returns the socket and the received `config`."""
    ws = await session.ws_connect(f"{base_url}/ext/{name}", params={"token": token})
    await ws.send_json({"v": 1, "type": "hello", "ext": name, "version": version})
    config = await next_json(ws)
    return ws, config


class RecordingHub(ExtensionHub):
    """Test hub: records calls of subclass methods; `fail_with` raises from `on_message`."""

    def __init__(self, clock: Clock, *, name: str = "test", label: str = "Test") -> None:
        super().__init__(name=name, label=label, clock=clock)
        self.connected_calls: list[None] = []
        self.disconnected_calls: list[None] = []
        self.messages: list[tuple[str, dict[str, Any]]] = []
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.fail_with: Exception | None = None
        self.finished_handlers = 0  # number of finished `handle` calls (also after `finally`)

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        try:
            return await super().handle(request)
        finally:
            self.finished_handlers += 1

    def config_payload(self) -> dict[str, Any]:
        return {"answer": 42}

    def on_connected(self) -> None:
        self.connected_calls.append(None)

    def on_disconnected(self) -> None:
        self.disconnected_calls.append(None)

    def on_message(self, type: str, payload: dict[str, Any]) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.messages.append((type, payload))

    def on_event(self, kind: str, data: dict[str, Any]) -> None:
        self.events.append((kind, data))
