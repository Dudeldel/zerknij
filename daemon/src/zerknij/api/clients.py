"""Client connections (spec §5): hello, snapshot, topics, events, actions.

A client talks over a transport (`ClientTransport`: WebSocket or USB). Everything that goes out to
the client passes through PrivacyGate (spec §6) at send time: the message is built under the
connection's send lock, with the session state read right before the write to the transport
(`ClientConnection.send`).
"""

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Awaitable, Callable
from functools import partial

import structlog
from aiohttp import WSCloseCode, web
from pydantic import BaseModel, ValidationError
from pydantic_core import PydanticSerializationError

from zerknij.api.protocol import (
    ActionErrorBody,
    ActionMsg,
    ActionResultMsg,
    ErrorMsg,
    EventMsg,
    HelloMsg,
    SnapshotMsg,
    SubscribeMsg,
    TopicMsg,
    client_message_adapter,
)
from zerknij.api.transport import ClientTransport, WsTransport
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.events import Event, EventBus, EventSubscription
from zerknij.core.privacy import PrivacyGate, is_active
from zerknij.core.store import StateStore, Subscription
from zerknij.core.topics import TopicState

log = structlog.get_logger(__name__)

HEARTBEAT_S = 15.0
CLOSE_TIMEOUT_S = 1.0
# Limit for the whole `close_all` (clients are closed in parallel). Stop budget: server.STOP_MAX_S.
CLOSE_ALL_TIMEOUT_S = 1.0
SESSION_ENDED_CODE = 4001
LOCKED_DURING_ACTION = "Komputer zablokowano w trakcie akcji; mogła się wykonać, wynik jest ukryty"

# Builds the message with `active` read under the send lock (ClientConnection.send).
MessageBuilder = Callable[[bool], BaseModel]


def project_action_result(result: ActionResultMsg, active: bool) -> ActionResultMsg:
    """Action result through the gate (spec §6): outside `active` only a `locked` error goes out.

    An action started under `active` may finish after locking. Its effect has already happened, but
    the result and the content of other errors stay hidden.
    """
    if active or (result.error is not None and result.error.code == "locked"):
        return result
    error = ActionErrorBody(code="locked", message=LOCKED_DURING_ACTION)
    return ActionResultMsg(id=result.id, ok=False, error=error)


class ClientHub:
    def __init__(
        self,
        store: StateStore,
        events: EventBus,
        gate: PrivacyGate,
        registry: ActionRegistry,
        *,
        version: str,
    ) -> None:
        self.store = store
        self.events = events
        self.gate = gate
        self.registry = registry
        self.version = version
        self._connections: set[ClientConnection] = set()
        self._closing = False

    def active(self) -> bool:
        return is_active(self.store.get("session"))

    def projected(self, topics: set[str] | None = None, *, active: bool) -> dict[str, TopicState]:
        """Topics after the gate. The caller reads `active` at send time."""
        return {
            name: self.gate.project_topic(name, state, active=active)
            for name, state in self.store.snapshot().items()
            if topics is None or name in topics
        }

    async def invoke(self, message: ActionMsg) -> ActionResultMsg:
        """Invokes an action. The result is still before the gate: `project_action_result`
        projects it.
        """
        try:
            result = await self.registry.invoke(message.name, message.params, active=self.active())
        except ActionError as exc:
            error = ActionErrorBody(code=exc.code, message=exc.message)
            return ActionResultMsg(id=message.id, ok=False, error=error)
        try:
            reply = ActionResultMsg(id=message.id, ok=True, result=result)
            reply.model_dump_json()  # a non-JSON result would only break the send
        except (ValidationError, PydanticSerializationError) as exc:
            # No exception text in the log, because it carries the action result.
            log.error("action_bad_result", action=message.name, error=type(exc).__name__)
            error = ActionErrorBody(code="failed", message=f"{message.name}: niepoprawny wynik")
            return ActionResultMsg(id=message.id, ok=False, error=error)
        return reply

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        # Without permessage-deflate: aiohttp compresses frames above 16 KiB in an executor, so
        # there would be an `await` between projection and the write to the transport
        # (ClientConnection.send).
        ws = web.WebSocketResponse(heartbeat=HEARTBEAT_S, timeout=CLOSE_TIMEOUT_S, compress=False)
        await ws.prepare(request)
        await self.serve(WsTransport(ws))
        return ws

    async def serve(self, transport: ClientTransport) -> None:
        """Registers the connection on the transport and handles it to the end."""
        if self._closing:
            # Connection accepted during shutdown: no hello and no snapshot, 4001 at once.
            await transport.close(SESSION_ENDED_CODE, b"session ended")
            return
        connection = ClientConnection(self, transport)
        self._connections.add(connection)
        try:
            await connection.serve()
        except ConnectionError as exc:
            log.debug("client_connection_error", error=str(exc))
        finally:
            self._connections.discard(connection)

    async def close_all(self) -> None:
        """Last snapshot with hidden content and closing with code 4001 (spec §6, §11).

        Clients are closed in parallel, the whole thing takes at most `CLOSE_ALL_TIMEOUT_S`, so a
        blocked client does not hold up the daemon stop. `eager_start`: a healthy client gets the
        snapshot and 4001 at once, before the forwarders send anything else.
        """
        self._closing = True
        loop = asyncio.get_running_loop()
        tasks = [
            asyncio.Task(connection.end_session(), loop=loop, eager_start=True)
            for connection in list(self._connections)
        ]
        try:
            async with asyncio.timeout(CLOSE_ALL_TIMEOUT_S):
                results = await asyncio.gather(*tasks, return_exceptions=True)
        except TimeoutError:
            # A client that does not receive: aiohttp will close the transport (cancelled `ws.close`
            # or `runner.cleanup`), and the disconnect makes it clear the screen (spec §6).
            log.warning("client_close_timeout", timeout_s=CLOSE_ALL_TIMEOUT_S)
            return
        for result in results:
            if isinstance(result, Exception):
                log.error("client_close_failed", exc_info=result)


class ClientConnection:
    def __init__(self, hub: ClientHub, transport: ClientTransport) -> None:
        self.hub = hub
        self.transport = transport
        self.topics: set[str] | None = None  # None: all
        self._send_lock = asyncio.Lock()
        self._action_tasks: set[asyncio.Task[None]] = set()

    async def send(self, build: MessageBuilder) -> None:
        """Builds and sends a message under the send lock (spec §6, fail-closed).

        `build` gets `active` read right before the write, with no `await` in between. A message
        projected under `active` therefore does not wait in the lock queue and will not go out after
        the screen is locked. `send_text` writes the bytes into the transport buffer before it
        yields control to the loop; it waits only afterwards (contract in `zerknij.api.transport`).
        Bytes that are already in the transport buffer at the moment of locking (a slow client) will
        go out anyway: this cannot be undone.
        """
        async with self._send_lock:
            if self.transport.closed:
                return
            message = build(self.hub.active())
            await self.transport.send_text(message.model_dump_json())

    async def send_snapshot(self) -> None:
        await self.send(self._snapshot)

    async def end_session(self) -> None:
        """Snapshot with hidden content regardless of session state, then code 4001 (spec §6)."""
        with contextlib.suppress(ConnectionError):
            await self.send(lambda _active: self._snapshot(active=False))
        await self.transport.close(SESSION_ENDED_CODE, b"session ended")

    async def serve(self) -> None:
        topics_sub = self.hub.store.subscribe()
        events_sub = self.hub.events.subscribe()
        forwarders: list[asyncio.Task[None]] = []
        try:
            hello = HelloMsg(daemon=self.hub.version, topics=self.hub.store.names())
            await self.send(lambda _active: hello)  # topic names and version are not content
            await self.send_snapshot()
            forwarders = [
                asyncio.create_task(self._guard(partial(self._forward_topics, topics_sub))),
                asyncio.create_task(self._guard(partial(self._forward_events, events_sub))),
            ]
            await self._receive()
        finally:
            # Subscriptions before `gather`: a repeated cancellation while waiting must not leave
            # them in the store and bus.
            topics_sub.close()
            events_sub.close()
            tasks = [*forwarders, *self._action_tasks]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def _snapshot(self, active: bool) -> SnapshotMsg:
        return SnapshotMsg(topics=self.hub.projected(self.topics, active=active))

    def _topic(self, name: str, state: TopicState, active: bool) -> TopicMsg:
        return TopicMsg(name=name, state=self.hub.gate.project_topic(name, state, active=active))

    def _event(self, event: Event, active: bool) -> EventMsg:
        projected = self.hub.gate.project_event(event, active=active)
        return EventMsg(kind=projected.kind, at=projected.at, data=projected.data)

    async def _guard(self, forward: Callable[[], Awaitable[None]]) -> None:
        """A forwarder ends only by cancellation; any other exit closes the connection.

        A client with a dead topic forwarder would not get a snapshot after locking, and a broken
        connection makes it clear the screen (spec §6), so closing is fail-closed.
        """
        try:
            await forward()
        except ConnectionError as exc:
            log.debug("client_connection_error", error=str(exc))
        except Exception as exc:
            # No exception text in the log, because it may carry topic or event data.
            log.error("client_forwarder_failed", error=type(exc).__name__)
        await self.transport.close(WSCloseCode.INTERNAL_ERROR, b"internal error")

    async def _forward_topics(self, subscription: Subscription) -> None:
        while True:
            batch = await subscription.next_batch()
            if "session" in batch:
                await self.send_snapshot()
                continue
            for name, state in batch.items():
                if self.topics is None or name in self.topics:
                    await self.send(partial(self._topic, name, state))

    async def _forward_events(self, subscription: EventSubscription) -> None:
        while True:
            event = await subscription.next()
            await self.send(partial(self._event, event))

    async def _receive(self) -> None:
        frames = self.transport.receive()
        try:
            async for frame in frames:
                await self._on_frame(frame)
        finally:
            # Transport generator closed at once, not only by the loop's finalizer.
            if isinstance(frames, AsyncGenerator):
                await frames.aclose()
        if self.transport.close_code not in (None, WSCloseCode.OK, SESSION_ENDED_CODE):
            log.info("client_disconnected", code=self.transport.close_code)

    async def _on_frame(self, frame: str | bytes) -> None:
        if isinstance(frame, bytes):
            await self._bad_message("Oczekiwano tekstu JSON")
            return
        try:
            message = client_message_adapter.validate_json(frame)
        except ValidationError as exc:
            await self._bad_message(str(exc.errors()[0]["msg"]))
            return
        if isinstance(message, SubscribeMsg):
            self.topics = set(message.topics)
            await self.send_snapshot()
        else:
            task = asyncio.create_task(self._run_action(message))
            self._action_tasks.add(task)
            task.add_done_callback(self._action_tasks.discard)

    async def _bad_message(self, text: str) -> None:
        await self.send(lambda _active: ErrorMsg(code="bad_message", message=text))

    async def _run_action(self, message: ActionMsg) -> None:
        result = await self.hub.invoke(message)
        try:
            # Gate at send time, not at call time: the action may have finished after locking.
            await self.send(partial(project_action_result, result))
        except ConnectionError as exc:
            log.debug("client_connection_error", error=str(exc))
