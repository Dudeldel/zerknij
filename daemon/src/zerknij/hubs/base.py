"""Base extension hub (spec §4.1, §8): one WS connection, `hello`, `config`, RPC.

The hub never sends anything to API clients: data from extensions reaches them only as topics and
events through `StateStore`/`EventBus` and `PrivacyGate` (spec §6). Input from extensions is
accepted also while locked.

Logs without content from the extension (spec §12): only the event name, `ext`, `type` (after the
pattern check), `reason` (a constant), `code`, `bytes`, `error` (class name) and `version` (after
validation). Never `id`, `params`, `result`, `error.message`, `payload` or `data`.
"""

import asyncio
import contextlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import structlog
from aiohttp import WSCloseCode, WSMessage, WSMsgType, web
from pydantic import ValidationError

from zerknij.api.clients import CLOSE_TIMEOUT_S, HEARTBEAT_S
from zerknij.core.actions import ActionError
from zerknij.core.clock import Clock
from zerknij.hubs.protocol import (
    BAD_HELLO_CODE,
    CODE_RE,
    EXT_PROTOCOL_VERSION,
    HELLO_TIMEOUT_S,
    KIND_RE,
    MAX_MESSAGE_BYTES,
    REPLACED_CODE,
    TYPE_RE,
    VERSION_RE,
    BadFrame,
    ExtCmdResult,
    ExtEvent,
    ExtHello,
    parse_frame,
)
from zerknij.sources.health import ExtensionHealth

log = structlog.get_logger(__name__)

NAME_RE = re.compile(r"^[a-z]{1,32}$")
STOPPING_MESSAGE = b"daemon stopping"


class ExtensionError(Exception):
    """Extension command error; `message` consists solely of constants (spec §12)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ExtensionUnavailable(ExtensionError):
    pass


class ExtensionTimeout(ExtensionError):
    pass


class ExtensionCommandFailed(ExtensionError):
    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def to_action_error(exc: ExtensionError) -> ActionError:
    if isinstance(exc, ExtensionTimeout):
        return ActionError("timeout", exc.message)
    if isinstance(exc, ExtensionCommandFailed):
        return ActionError("failed", exc.message)
    return ActionError("unavailable", exc.message)


class HubSubscription:
    """Hub state change notifications, with coalescing like `StateStore.Subscription`."""

    def __init__(self, hub: "ExtensionHub") -> None:
        self._hub = hub
        self._dirty = asyncio.Event()
        self._dirty.set()  # the first `wait()` returns at once

    def mark(self) -> None:
        self._dirty.set()

    async def wait(self) -> None:
        await self._dirty.wait()
        self._dirty.clear()

    def close(self) -> None:
        self._hub._unsubscribe(self)


class _Connection:
    """One WS connection of an extension with a send lock."""

    def __init__(self, ws: web.WebSocketResponse) -> None:
        self.ws = ws
        self._send_lock = asyncio.Lock()

    async def send(self, message: Mapping[str, Any]) -> None:
        # `ensure_ascii`: a lone surrogate in the parameters will not break the frame's UTF-8
        # encoding.
        text = json.dumps(message)
        async with self._send_lock:
            if self.ws.closed:
                raise ConnectionResetError("Połączenie z rozszerzeniem zamknięte")
            await self.ws.send_str(text)

    async def close(self, code: int, message: bytes) -> None:
        await self.ws.close(code=code, message=message)


@dataclass
class _Pending:
    """Pending command. The future gets the result or error as a value, not an exception: one
    resolved after the caller was cancelled will not report "Future exception was never
    retrieved".
    """

    connection: _Connection
    future: "asyncio.Future[ExtCmdResult | ExtensionError]"


class ExtensionHub:
    """Hub of one extension: at most one connection is active (a newer one replaces it)."""

    def __init__(self, *, name: str, label: str, clock: Clock) -> None:
        if NAME_RE.fullmatch(name) is None:
            raise ValueError(f"Niepoprawna nazwa huba: {name!r}")
        self.name = name
        self.label = label
        self._clock = clock
        self._active: _Connection | None = None
        self._connections: set[_Connection] = set()
        self._pending: dict[str, _Pending] = {}
        self._next_id = 1
        self._version: str | None = None
        self._since: datetime = clock.now()
        self._subscriptions: list[HubSubscription] = []
        self._connected_event = asyncio.Event()
        self._closing = False
        self._tasks: set[asyncio.Task[None]] = set()

    # --- state ---

    @property
    def connected(self) -> bool:
        return self._active is not None

    @property
    def closing(self) -> bool:
        """Whether `close()` has already started (read only)."""
        return self._closing

    @property
    def pending_requests(self) -> int:
        return len(self._pending)

    def health(self) -> ExtensionHealth:
        return ExtensionHealth(connected=self.connected, version=self._version, since=self._since)

    def subscribe(self) -> HubSubscription:
        subscription = HubSubscription(self)
        self._subscriptions.append(subscription)
        return subscription

    def _unsubscribe(self, subscription: HubSubscription) -> None:
        with contextlib.suppress(ValueError):
            self._subscriptions.remove(subscription)

    def notify(self) -> None:
        for subscription in self._subscriptions:
            subscription.mark()

    async def wait_connected(self, timeout_s: float) -> bool:
        if self.connected:
            return True
        try:
            async with asyncio.timeout(timeout_s):
                await self._connected_event.wait()
        except TimeoutError:
            return False
        return True

    # --- methods for subclasses ---

    def config_payload(self) -> dict[str, Any]:
        return {}

    def on_connected(self) -> None:
        pass

    def on_disconnected(self) -> None:
        pass

    def on_message(self, type: str, payload: dict[str, Any]) -> None:
        log.info("ext_message_ignored", ext=self.name, type=type)

    def on_event(self, kind: str, data: dict[str, Any]) -> None:
        log.info("ext_event_ignored", ext=self.name)

    # --- WS ---

    def routes(self) -> list[web.RouteDef]:
        return [web.get(f"/ext/{self.name}", self.handle)]

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        # The token was already checked by the API application's middleware, before the connection
        # handshake (§5.1).
        ws = web.WebSocketResponse(
            heartbeat=HEARTBEAT_S,
            timeout=CLOSE_TIMEOUT_S,
            compress=False,
            max_msg_size=MAX_MESSAGE_BYTES,
        )
        await ws.prepare(request)
        if self._closing:
            await ws.close(code=WSCloseCode.GOING_AWAY, message=STOPPING_MESSAGE)
            return ws
        connection = _Connection(ws)
        self._connections.add(connection)
        try:
            hello = await self._receive_hello(ws)
            if hello is not None and await self._accept(connection, hello):
                await self._receive(connection)
        except ConnectionError as exc:
            log.debug("ext_connection_error", ext=self.name, error=type(exc).__name__)
        finally:
            self._connections.discard(connection)
            if self._active is connection:
                self._disconnected(connection)
        return ws

    async def _receive_hello(self, ws: web.WebSocketResponse) -> ExtHello | None:
        """Validated `hello` or `None` (connection closed with code `BAD_HELLO_CODE` or by the
        extension)."""
        try:
            message = await ws.receive(timeout=HELLO_TIMEOUT_S)
        except TimeoutError:
            outcome: ExtHello | str | None = "timeout"
        else:
            outcome = self._check_hello(message)
        if isinstance(outcome, str):
            log.warning("ext_bad_hello", ext=self.name, reason=outcome)
            await ws.close(code=BAD_HELLO_CODE, message=b"bad hello")
            return None
        return outcome

    def _check_hello(self, message: WSMessage) -> ExtHello | str | None:
        """`hello`, the rejection reason (a constant) or `None` when the connection has already
        ended.
        """
        if message.type == WSMsgType.BINARY:
            return "binary"
        if message.type != WSMsgType.TEXT:
            return None  # closed by the extension or a frame over the limit (1009)
        try:
            frame = parse_frame(message.data)
        except BadFrame as exc:
            return exc.reason
        if frame["type"] != "hello":
            return "type"
        try:
            hello = ExtHello.model_validate(frame)
        except ValidationError:
            return "fields"
        if VERSION_RE.fullmatch(hello.version) is None:
            return "fields"
        if hello.ext != self.name:
            return "ext"
        return hello

    async def _accept(self, connection: _Connection, hello: ExtHello) -> bool:
        if self._closing:
            # `hello` during shutdown: no `config` and no state change.
            await connection.close(WSCloseCode.GOING_AWAY, STOPPING_MESSAGE)
            return False
        config = {**self.config_payload(), "v": EXT_PROTOCOL_VERSION, "type": "config"}
        previous = self._active
        # Switch without `await`: the old connection's `finally` already sees the new one as active.
        self._active = connection
        self._version = hello.version
        self._since = self._clock.now()
        self._connected_event.set()
        if previous is not None:
            self._fail_pending(previous)
            log.info("ext_replaced", ext=self.name)
            # In the background: an old connection that does not answer the close will not delay
            # `config` or the receipt of the new one's frames.
            task = asyncio.create_task(self._close_replaced(previous))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        # `config` as the first message: the new connection's send lock is free, so `send` takes it
        # without yielding control to the loop, before `request` (e.g. after `wait_connected`)
        # manages to send a command.
        await self._send_config(connection, config)
        self._call_handler(self.on_connected, reason="on_connected")
        self.notify()
        log.info("ext_connected", ext=self.name, version=hello.version)
        return True

    async def _send_config(self, connection: _Connection, config: Mapping[str, Any]) -> None:
        # Failed send: the receive loop will end shortly and handle the disconnect.
        with contextlib.suppress(ConnectionError):
            await connection.send(config)

    async def _close_replaced(self, connection: _Connection) -> None:
        with contextlib.suppress(TimeoutError, ConnectionError):
            async with asyncio.timeout(CLOSE_TIMEOUT_S):
                await connection.close(REPLACED_CODE, b"replaced")

    async def _receive(self, connection: _Connection) -> None:
        async for message in connection.ws:
            if message.type == WSMsgType.TEXT:
                self._dispatch(connection, message.data)
            elif message.type == WSMsgType.BINARY:
                log.warning(
                    "ext_bad_frame", ext=self.name, reason="binary", bytes=len(message.data)
                )

    def _dispatch(self, connection: _Connection, data: str) -> None:
        size = len(data.encode("utf-8", "surrogatepass"))
        if connection is not self._active:
            # A replaced connection receives frames until it gets 4002: its state must not reach the
            # subclass after the new one's `on_connected`.
            log.debug("ext_stale_frame", ext=self.name, bytes=size)
            return
        try:
            frame = parse_frame(data)
        except BadFrame as exc:
            log.warning("ext_bad_frame", ext=self.name, reason=exc.reason, bytes=size)
            return
        kind: str = frame["type"]
        if kind == "ping":
            return  # Chrome service worker activity (§8.1); liveness is checked by the WS heartbeat
        if kind == "hello":
            log.warning("ext_duplicate_hello", ext=self.name)
        elif kind == "cmd_result":
            self._on_cmd_result(connection, frame, size)
        elif kind == "event":
            self._on_event(frame, size)
        else:
            payload = {key: value for key, value in frame.items() if key not in ("v", "type")}
            self._call_handler(lambda: self.on_message(kind, payload), type=kind)

    def _on_cmd_result(self, connection: _Connection, frame: dict[str, Any], size: int) -> None:
        try:
            result = ExtCmdResult.model_validate(frame)
        except ValidationError:
            log.warning(
                "ext_bad_frame", ext=self.name, reason="fields", type="cmd_result", bytes=size
            )
            return
        pending = self._pending.get(result.id)
        if pending is None or pending.connection is not connection or pending.future.done():
            log.info("ext_unexpected_result", ext=self.name)
            return
        del self._pending[result.id]
        pending.future.set_result(result)

    def _on_event(self, frame: dict[str, Any], size: int) -> None:
        try:
            event = ExtEvent.model_validate(frame)
        except ValidationError:
            log.warning("ext_bad_frame", ext=self.name, reason="fields", type="event", bytes=size)
            return
        if KIND_RE.fullmatch(event.kind) is None:
            log.warning("ext_bad_frame", ext=self.name, reason="kind", type="event", bytes=size)
            return
        self._call_handler(lambda: self.on_event(event.kind, event.data), type="event")

    def _call_handler(self, handler: Callable[[], None], **fields: str) -> None:
        """Subclass method; from the exception only the class name goes to the log (the message
        carries content).

        `fields` is `type` (the frame type after the pattern check) or `reason` (a constant).
        """
        try:
            handler()
        except Exception as exc:
            log.error("ext_handler_failed", ext=self.name, error=type(exc).__name__, **fields)

    def _disconnected(self, connection: _Connection) -> None:
        self._active = None
        self._since = self._clock.now()
        self._connected_event.clear()
        self._fail_pending(connection)
        self._call_handler(self.on_disconnected, reason="on_disconnected")
        self.notify()
        log.info("ext_disconnected", ext=self.name, code=connection.ws.close_code)

    def _fail_pending(self, connection: _Connection | None = None) -> None:
        """Ends the connection's pending commands (`None`: all) with `ExtensionUnavailable`."""
        message = f"{self.label}: rozszerzenie rozłączyło się w trakcie komendy"
        for request_id, pending in list(self._pending.items()):
            if connection is None or pending.connection is connection:
                del self._pending[request_id]
                if not pending.future.done():
                    pending.future.set_result(ExtensionUnavailable(message))

    # --- RPC ---

    async def request(
        self, cmd: str, params: Mapping[str, Any] | None = None, *, timeout_s: float
    ) -> dict[str, Any]:
        """Command `cmd` to the extension (spec §4.1); errors as `ExtensionError`."""
        if TYPE_RE.fullmatch(cmd) is None:
            raise ValueError(f"Niepoprawna nazwa komendy: {cmd!r}")
        not_connected = f"{self.label}: rozszerzenie niepołączone"
        connection = self._active
        if connection is None or self._closing:
            # During shutdown we send nothing any more.
            raise ExtensionUnavailable(not_connected)
        request_id = f"d{self._next_id}"
        self._next_id += 1
        message = {
            "v": EXT_PROTOCOL_VERSION,
            "type": "cmd",
            "id": request_id,
            "name": cmd,
            "params": dict(params or {}),
        }
        pending = _Pending(connection, asyncio.get_running_loop().create_future())
        self._pending[request_id] = pending
        try:
            async with asyncio.timeout(timeout_s):
                try:
                    await connection.send(message)
                except ConnectionError:
                    raise ExtensionUnavailable(not_connected) from None
                outcome = await pending.future
        except TimeoutError:
            raise ExtensionTimeout(
                f"{self.label}: brak odpowiedzi rozszerzenia w {timeout_s:g} s"
            ) from None
        finally:
            self._pending.pop(request_id, None)
            if not pending.future.done():
                pending.future.cancel()
        if isinstance(outcome, ExtensionError):
            raise outcome
        if outcome.ok:
            return outcome.result if outcome.result is not None else {}
        code = "unknown"
        if outcome.error is not None and CODE_RE.fullmatch(outcome.error.code) is not None:
            code = outcome.error.code
        raise ExtensionCommandFailed(
            f"{self.label}: komenda {cmd} nie powiodła się ({code})", code=code
        )

    # --- shutdown ---

    async def close(self) -> None:
        """Closes the connections with code 1001 within `CLOSE_TIMEOUT_S`; idempotent."""
        if self._closing:
            return
        self._closing = True
        self._fail_pending()
        closing = [
            *(c.close(WSCloseCode.GOING_AWAY, STOPPING_MESSAGE) for c in self._connections),
            *self._tasks,  # closing the replaced connections
        ]
        if not closing:
            return
        try:
            async with asyncio.timeout(CLOSE_TIMEOUT_S):
                await asyncio.gather(*closing, return_exceptions=True)
        except TimeoutError:
            log.warning("ext_close_timeout", ext=self.name)
