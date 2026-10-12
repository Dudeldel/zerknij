"""Client transport: what `ClientConnection` uses to talk to the display (WebSocket or USB).

Fail-closed contract (daemon spec §6): `ClientConnection.send` builds the message with the session
state read under the send lock and immediately calls `send_text`. The transport must write the whole
message bytes into its output buffer before the `send_text` coroutine first yields control to the
loop; waiting (drain, flow control) is allowed only afterwards. A transport that yields control
before the write (e.g. compression in an executor and a lock on the writer's compressor, a queue
with a separate writing task) breaks the gate: a message projected under `active` could go out after
the screen is locked. Bytes that are already in the buffer at the moment of locking will go out
anyway: this cannot be undone.
"""

from collections.abc import AsyncIterator
from typing import Protocol

from aiohttp import WSMsgType, web


class ClientTransport(Protocol):
    @property
    def closed(self) -> bool:
        """Transport closed by either side; sending no longer does anything."""
        ...

    @property
    def close_code(self) -> int | None:
        """Close code (as in WS), `None` before closing or without a code."""
        ...

    async def send_text(self, data: str) -> None:
        """One protocol message.

        The bytes go into the transport buffer before the first yield of control (the fail-closed
        contract in the module description). A closed transport gives `ConnectionError`.
        """
        ...

    def receive(self) -> AsyncIterator[str | bytes]:
        """Messages from the client: text or bytes. Ends when the transport closes."""
        ...

    async def close(self, code: int, message: bytes = b"") -> None:
        """Closes the transport with a code (as in WS). Closing again does nothing."""
        ...


class WsTransport:
    """aiohttp WebSocket as the client transport.

    Requires a response without permessage-deflate (`ClientHub.handle`): aiohttp compresses frames
    above 16 KiB in an executor (under the writer's compressor lock), so there would be an `await`
    before the write to the buffer.
    """

    def __init__(self, ws: web.WebSocketResponse) -> None:
        self._ws = ws

    @property
    def closed(self) -> bool:
        return self._ws.closed

    @property
    def close_code(self) -> int | None:
        return self._ws.close_code

    async def send_text(self, data: str) -> None:
        if self._ws.closed:
            raise ConnectionResetError("WebSocket zamknięty")
        # Without compression `send_str` writes the frame to the transport before the first `await`
        # (it waits only for the drain).
        await self._ws.send_str(data)

    async def receive(self) -> AsyncIterator[str | bytes]:
        # Iteration ends on CLOSE/CLOSING/CLOSED; other types (e.g. ERROR) are skipped.
        async for frame in self._ws:
            if frame.type == WSMsgType.TEXT:
                yield frame.data
            elif frame.type == WSMsgType.BINARY:
                yield frame.data

    async def close(self, code: int, message: bytes = b"") -> None:
        await self._ws.close(code=code, message=message)
