"""Połączenia klientów (spec §5): hello, snapshot, tematy, zdarzenia, akcje.

Klient rozmawia po transporcie (`ClientTransport`: WebSocket albo USB). Wszystko, co
wychodzi do klienta, przechodzi przez PrivacyGate (spec §6) w chwili wysyłki: wiadomość
powstaje pod blokadą wysyłki połączenia, ze stanem sesji odczytanym tuż przed zapisem do
transportu (`ClientConnection.send`).
"""

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Awaitable, Callable
from functools import partial

import structlog
from aiohttp import WSCloseCode, web
from pydantic import BaseModel, ValidationError
from pydantic_core import PydanticSerializationError

from deskstation.api.protocol import (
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
from deskstation.api.transport import ClientTransport, WsTransport
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.core.events import Event, EventBus, EventSubscription
from deskstation.core.privacy import PrivacyGate, is_active
from deskstation.core.store import StateStore, Subscription
from deskstation.core.topics import TopicState

log = structlog.get_logger(__name__)

HEARTBEAT_S = 15.0
CLOSE_TIMEOUT_S = 1.0
# Limit całego `close_all` (klienci zamykani równolegle). Budżet zatrzymania: server.STOP_MAX_S.
CLOSE_ALL_TIMEOUT_S = 1.0
SESSION_ENDED_CODE = 4001
LOCKED_DURING_ACTION = "Komputer zablokowano w trakcie akcji; mogła się wykonać, wynik jest ukryty"

# Buduje wiadomość z `active` odczytanym pod blokadą wysyłki (ClientConnection.send).
MessageBuilder = Callable[[bool], BaseModel]


def project_action_result(result: ActionResultMsg, active: bool) -> ActionResultMsg:
    """Wynik akcji przez bramkę (spec §6): poza `active` wychodzi wyłącznie błąd `locked`.

    Akcja zaczęta przy `active` może skończyć się po blokadzie. Jej skutek już zaszedł,
    ale wynik i treść innych błędów zostają ukryte.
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
        """Tematy po bramce. `active` odczytuje wołający w chwili wysyłki."""
        return {
            name: self.gate.project_topic(name, state, active=active)
            for name, state in self.store.snapshot().items()
            if topics is None or name in topics
        }

    async def invoke(self, message: ActionMsg) -> ActionResultMsg:
        """Wywołuje akcję. Wynik jest jeszcze przed bramką: rzutuje go `project_action_result`."""
        try:
            result = await self.registry.invoke(message.name, message.params, active=self.active())
        except ActionError as exc:
            error = ActionErrorBody(code=exc.code, message=exc.message)
            return ActionResultMsg(id=message.id, ok=False, error=error)
        try:
            reply = ActionResultMsg(id=message.id, ok=True, result=result)
            reply.model_dump_json()  # wynik spoza JSON wywróciłby dopiero wysyłkę
        except (ValidationError, PydanticSerializationError) as exc:
            # Bez treści wyjątku w logu, bo niesie wynik akcji.
            log.error("action_bad_result", action=message.name, error=type(exc).__name__)
            error = ActionErrorBody(code="failed", message=f"{message.name}: niepoprawny wynik")
            return ActionResultMsg(id=message.id, ok=False, error=error)
        return reply

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        # Bez permessage-deflate: ramki powyżej 16 KiB aiohttp kompresuje w executorze, więc
        # między rzutowaniem a zapisem do transportu byłby `await` (ClientConnection.send).
        ws = web.WebSocketResponse(heartbeat=HEARTBEAT_S, timeout=CLOSE_TIMEOUT_S, compress=False)
        await ws.prepare(request)
        await self.serve(WsTransport(ws))
        return ws

    async def serve(self, transport: ClientTransport) -> None:
        """Rejestruje połączenie na transporcie i obsługuje je do końca."""
        if self._closing:
            # Połączenie przyjęte w trakcie zatrzymania: bez hello i snapshotu, od razu 4001.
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
        """Ostatni snapshot z ukrytą treścią i zamknięcie kodem 4001 (spec §6, §11).

        Klienci zamykani są równolegle, całość trwa najwyżej `CLOSE_ALL_TIMEOUT_S`, więc
        zablokowany klient nie wstrzyma zatrzymania daemona. `eager_start`: zdrowy klient
        dostaje snapshot i 4001 od razu, zanim forwardery wyślą cokolwiek innego.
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
            # Klient, który nie odbiera: transport zamknie aiohttp (anulowane `ws.close` albo
            # `runner.cleanup`), a rozłączenie każe mu wyczyścić ekran (spec §6).
            log.warning("client_close_timeout", timeout_s=CLOSE_ALL_TIMEOUT_S)
            return
        for result in results:
            if isinstance(result, Exception):
                log.error("client_close_failed", exc_info=result)


class ClientConnection:
    def __init__(self, hub: ClientHub, transport: ClientTransport) -> None:
        self.hub = hub
        self.transport = transport
        self.topics: set[str] | None = None  # None: wszystkie
        self._send_lock = asyncio.Lock()
        self._action_tasks: set[asyncio.Task[None]] = set()

    async def send(self, build: MessageBuilder) -> None:
        """Buduje i wysyła wiadomość pod blokadą wysyłki (spec §6, fail-closed).

        `build` dostaje `active` odczytane tuż przed zapisem, bez `await` pomiędzy. Wiadomość
        zrzutowana przy `active` nie czeka więc w kolejce do blokady i nie wyjdzie po
        zablokowaniu ekranu. `send_text` wpisuje bajty do bufora transportu, zanim odda
        sterowanie pętli; czeka dopiero potem (kontrakt w `deskstation.api.transport`).
        Bajty, które w chwili blokady już są w buforze transportu (wolny klient), i tak
        wyjdą: tego nie da się cofnąć.
        """
        async with self._send_lock:
            if self.transport.closed:
                return
            message = build(self.hub.active())
            await self.transport.send_text(message.model_dump_json())

    async def send_snapshot(self) -> None:
        await self.send(self._snapshot)

    async def end_session(self) -> None:
        """Snapshot z ukrytą treścią niezależnie od stanu sesji, potem kod 4001 (spec §6)."""
        with contextlib.suppress(ConnectionError):
            await self.send(lambda _active: self._snapshot(active=False))
        await self.transport.close(SESSION_ENDED_CODE, b"session ended")

    async def serve(self) -> None:
        topics_sub = self.hub.store.subscribe()
        events_sub = self.hub.events.subscribe()
        forwarders: list[asyncio.Task[None]] = []
        try:
            hello = HelloMsg(daemon=self.hub.version, topics=self.hub.store.names())
            await self.send(lambda _active: hello)  # nazwy tematów i wersja to nie treść
            await self.send_snapshot()
            forwarders = [
                asyncio.create_task(self._guard(partial(self._forward_topics, topics_sub))),
                asyncio.create_task(self._guard(partial(self._forward_events, events_sub))),
            ]
            await self._receive()
        finally:
            # Subskrypcje przed `gather`: ponowne anulowanie w trakcie czekania nie może ich
            # zostawić w magazynie i szynie.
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
        """Forwarder kończy się tylko anulowaniem; każde inne wyjście zamyka połączenie.

        Klient z martwym forwarderem tematów nie dostałby snapshotu po blokadzie, a zerwane
        połączenie każe mu wyczyścić ekran (spec §6), więc zamknięcie jest fail-closed.
        """
        try:
            await forward()
        except ConnectionError as exc:
            log.debug("client_connection_error", error=str(exc))
        except Exception as exc:
            # Bez treści wyjątku w logu, bo może nieść dane tematu lub zdarzenia.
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
            # Generator transportu domknięty od razu, nie dopiero przez finalizator pętli.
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
            # Bramka w chwili wysyłki, nie wywołania: akcja mogła skończyć się po blokadzie.
            await self.send(partial(project_action_result, result))
        except ConnectionError as exc:
            log.debug("client_connection_error", error=str(exc))
