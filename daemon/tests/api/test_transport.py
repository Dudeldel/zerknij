"""Transport klienta (plan ekranu ESP, zadanie D2): ClientHub.serve na atrapie w pamięci.

Atrapa zapisuje każdą wiadomość razem ze stanem sesji w chwili wpisania do bufora oraz
z tym, czy wpis nastąpił w tym samym kroku pętli co odczyt `hub.active()` przy budowie
(warunek bramki z §6 specu daemona: bez `await` między budową a zapisem).
"""

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient
from pydantic import BaseModel, ConfigDict

from deskstation.api.clients import SESSION_ENDED_CODE, ClientHub
from deskstation.api.server import build_app
from deskstation.api.transport import WsTransport
from deskstation.core.actions import ActionRegistry
from deskstation.core.db import Database
from deskstation.core.events import EventBus
from deskstation.core.privacy import PrivacyGate
from deskstation.core.store import StateStore
from deskstation.sources.session_logic import SessionData, SessionStateName
from tests.helpers.clock import FakeClock
from tests.helpers.wait import wait_until

TOKEN = "t" * 40


class EchoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class Mail(BaseModel):
    subject: str


async def echo(params: EchoParams) -> dict[str, Any]:
    return {"text": params.text}


class StepProbe:
    """Czy od odczytu `hub.active()` pętla wykonała choć jeden krok.

    Odczyt oznacza bieżące zadanie jako świeże i kolejkuje w pętli zdjęcie znacznika.
    Każde oddanie sterowania przez zadanie wznawia je dopiero po tym wywołaniu, więc
    znacznik obecny w chwili zapisu znaczy: zapis w tym samym kroku pętli co odczyt.
    """

    def __init__(self, hub: ClientHub, monkeypatch: pytest.MonkeyPatch) -> None:
        self.read_active: Callable[[], bool] = hub.active
        self._fresh: set[asyncio.Task[Any]] = set()
        monkeypatch.setattr(hub, "active", self._active)

    def _active(self) -> bool:
        task = asyncio.current_task()
        if task is not None:
            self._fresh.add(task)
            asyncio.get_running_loop().call_soon(self._fresh.discard, task)
        return self.read_active()

    def same_step(self) -> bool:
        return asyncio.current_task() in self._fresh


@dataclass
class Write:
    message: dict[str, Any]
    raw: str
    active: bool  # stan sesji w chwili wpisu do bufora
    same_step: bool  # wpis w tym samym kroku pętli co odczyt `active` przy budowie


class MemoryTransport:
    """Transport w pamięci: wpis do bufora synchronicznie, potem opcjonalne czekanie (drain)."""

    def __init__(self, probe: StepProbe, *, lazy: bool = False) -> None:
        self.probe = probe
        self.writes: list[Write] = []
        self.closes: list[tuple[int, bytes]] = []
        self.drain = asyncio.Event()
        self.drain.set()
        self._lazy = lazy  # wadliwy transport: oddaje sterowanie przed wpisem
        self.receivers: list[AsyncGenerator[str | bytes]] = []  # generatory z `receive()`
        self._incoming: asyncio.Queue[str | bytes | None] = asyncio.Queue()
        self._closed = False
        self._close_code: int | None = None

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def close_code(self) -> int | None:
        return self._close_code

    async def send_text(self, data: str) -> None:
        if self._lazy:
            await asyncio.sleep(0)
        if self._closed:
            raise ConnectionResetError("transport zamknięty")
        self.writes.append(
            Write(json.loads(data), data, self.probe.read_active(), self.probe.same_step())
        )
        await self.drain.wait()

    def receive(self) -> AsyncIterator[str | bytes]:
        frames = self._frames()
        self.receivers.append(frames)
        return frames

    async def _frames(self) -> AsyncGenerator[str | bytes]:
        while (item := await self._incoming.get()) is not None:
            yield item

    async def close(self, code: int, message: bytes = b"") -> None:
        if self._closed:
            return
        self._closed = True
        self._close_code = code
        self.closes.append((code, message))
        self._incoming.put_nowait(None)

    def feed(self, item: str | bytes) -> None:
        self._incoming.put_nowait(item)

    def disconnect(self) -> None:
        """Klient rozłącza się sam."""
        self._closed = True
        self._incoming.put_nowait(None)

    def types(self) -> list[str]:
        return [write.message["type"] for write in self.writes]

    def written_while_locked(self, needle: str) -> list[str]:
        return [write.raw for write in self.writes if not write.active and needle in write.raw]


@dataclass
class Harness:
    clock: FakeClock
    store: StateStore
    events: EventBus
    hub: ClientHub
    probe: StepProbe

    def session(self, state: SessionStateName) -> None:
        self.store.publish("session", SessionData(state=state, since=self.clock.now()))

    def transport(self, *, lazy: bool = False) -> MemoryTransport:
        return MemoryTransport(self.probe, lazy=lazy)


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> Harness:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    for name in ("session", "clock", "mail", "jira"):
        store.register(name)
    events = EventBus(clock)
    registry = ActionRegistry()
    registry.register("echo", EchoParams, echo)
    hub = ClientHub(store, events, PrivacyGate(show_counts=True), registry, version="test")
    return Harness(clock, store, events, hub, StepProbe(hub, monkeypatch))


async def settle() -> None:
    """Kilka obrotów pętli: obudzone forwardery dochodzą do czekania na blokadę wysyłki."""
    for _ in range(5):
        await asyncio.sleep(0)


async def start(harness: Harness, transport: MemoryTransport) -> asyncio.Task[None]:
    serving = asyncio.create_task(harness.hub.serve(transport))
    await wait_until(lambda: len(transport.writes) >= 2)
    return serving


# Zgodność MemoryTransport i WsTransport z ClientTransport sprawdza mypy: oba trafiają do
# `ClientHub.serve(transport: ClientTransport)` (testy niżej i `ClientHub.handle`).


async def test_hello_then_snapshot(harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    harness.store.publish("mail", Mail(subject="Faktura"))
    transport = harness.transport()
    serving = await start(harness, transport)
    assert transport.types() == ["hello", "snapshot"]
    assert transport.writes[0].message["topics"] == ["session", "clock", "mail", "jira"]
    assert transport.writes[1].message["topics"]["mail"]["data"] == {"subject": "Faktura"}
    assert all(write.same_step for write in transport.writes)
    transport.disconnect()
    await asyncio.wait_for(serving, 2)
    assert harness.hub._connections == set()
    assert harness.store._subscriptions == []
    assert harness.events._subscriptions == []


async def test_action_gets_result(harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    transport = harness.transport()
    serving = await start(harness, transport)
    action = {"type": "action", "id": "a1", "name": "echo", "params": {"text": "hej"}}
    transport.feed(json.dumps(action))
    await wait_until(lambda: "action_result" in transport.types())
    reply = transport.writes[-1].message
    assert (reply["id"], reply["ok"], reply["result"]) == ("a1", True, {"text": "hej"})
    assert transport.writes[-1].same_step
    transport.disconnect()
    await asyncio.wait_for(serving, 2)


async def test_lock_sends_snapshot_without_content(harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    harness.store.publish("mail", Mail(subject="Faktura"))
    transport = harness.transport()
    serving = await start(harness, transport)
    harness.session(SessionStateName.LOCKED)
    await wait_until(lambda: len(transport.writes) == 3)
    snapshot = transport.writes[2]
    assert snapshot.message["type"] == "snapshot"
    assert snapshot.message["topics"]["mail"]["status"] == "redacted"
    assert "Faktura" not in snapshot.raw
    assert (snapshot.active, snapshot.same_step) == (False, True)
    transport.disconnect()
    await asyncio.wait_for(serving, 2)


async def test_close_all_sends_redacted_snapshot_then_4001(harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    harness.store.publish("mail", Mail(subject="Faktura"))
    transport = harness.transport()
    serving = await start(harness, transport)
    await harness.hub.close_all()
    assert transport.types() == ["hello", "snapshot", "snapshot"]
    assert transport.writes[2].message["topics"]["mail"]["status"] == "redacted"
    assert "Faktura" not in transport.writes[2].raw
    assert transport.closes == [(SESSION_ENDED_CODE, b"session ended")]
    await asyncio.wait_for(serving, 2)
    assert harness.hub._connections == set()


async def test_bytes_from_client_get_bad_message(harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    transport = harness.transport()
    serving = await start(harness, transport)
    transport.feed(b"\x00\x01")
    await wait_until(lambda: len(transport.writes) == 3)
    error = transport.writes[2].message
    assert (error["type"], error["code"]) == ("error", "bad_message")
    transport.disconnect()
    await asyncio.wait_for(serving, 2)


async def test_message_queued_while_active_is_built_when_written(harness: Harness) -> None:
    """Fail-closed: wiadomość zamówiona przy `active` i zapisana po blokadzie nie niesie treści."""
    harness.session(SessionStateName.ACTIVE)
    transport = harness.transport()
    serving = await start(harness, transport)
    transport.drain.clear()  # wolny klient: forwarder tematów trzyma blokadę wysyłki
    harness.store.publish("mail", Mail(subject="Faktura"))
    await wait_until(lambda: any("Faktura" in write.raw for write in transport.writes))
    harness.events.emit("new_item", {"topic": "mail", "id": "2", "title": "Tajne"})
    harness.store.publish("jira", Mail(subject="Tajne"))
    await settle()  # zdarzenie i temat czekają w kolejce do blokady wysyłki
    harness.session(SessionStateName.LOCKED)
    transport.drain.set()
    await wait_until(lambda: transport.types()[-1:] == ["snapshot"] and len(transport.writes) > 4)
    await settle()
    assert transport.written_while_locked("Tajne") == []
    assert all(write.same_step for write in transport.writes)
    after_lock = [write for write in transport.writes if not write.active]
    assert after_lock, "po blokadzie powinny wyjść wiadomości bez treści"
    assert [write.message["type"] for write in transport.writes if write.active][-1] == "topic"
    transport.disconnect()
    await asyncio.wait_for(serving, 2)


async def test_probe_detects_await_between_build_and_write(harness: Harness) -> None:
    """Atrapa wykrywa transport, który oddaje sterowanie przed wpisem do bufora."""
    harness.session(SessionStateName.ACTIVE)
    transport = harness.transport(lazy=True)
    serving = await start(harness, transport)
    assert [write.same_step for write in transport.writes] == [False, False]
    transport.disconnect()
    await asyncio.wait_for(serving, 2)


async def test_receive_generator_closed_after_cancel_mid_frame(harness: Harness) -> None:
    """Anulowanie w trakcie obsługi ramki (generator stoi na `yield`) domyka generator od razu."""
    harness.session(SessionStateName.ACTIVE)
    transport = harness.transport()
    serving = await start(harness, transport)
    transport.drain.clear()  # odpowiedź `bad_message` utknie w drain
    transport.feed(b"\x00")
    await wait_until(lambda: len(transport.writes) == 3)
    (frames,) = transport.receivers
    assert frames.ag_frame is not None  # generator wstrzymany na `yield`
    serving.cancel()
    with pytest.raises(asyncio.CancelledError):
        await serving
    assert frames.ag_frame is None
    assert harness.hub._connections == set()


async def test_serve_while_closing_closes_with_4001_without_hello(harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    await harness.hub.close_all()
    transport = harness.transport()
    await asyncio.wait_for(harness.hub.serve(transport), 2)
    assert transport.writes == []
    assert transport.closes == [(SESSION_ENDED_CODE, b"session ended")]
    assert harness.hub._connections == set()


async def test_close_all_covers_every_transport(
    aiohttp_client: Callable[[web.Application], Any], harness: Harness
) -> None:
    harness.session(SessionStateName.ACTIVE)
    client: TestClient[Any, Any] = await aiohttp_client(build_app(harness.hub, TOKEN))
    ws = await client.ws_connect("/api/v1/ws", headers={"Authorization": f"Bearer {TOKEN}"})
    for _ in range(2):
        await ws.receive_json(timeout=2)
    transport = harness.transport()
    serving = await start(harness, transport)
    assert len(harness.hub._connections) == 2
    await harness.hub.close_all()
    assert (await ws.receive_json(timeout=2))["type"] == "snapshot"
    closing = await ws.receive(timeout=2)
    assert (closing.type, closing.data) == (aiohttp.WSMsgType.CLOSE, SESSION_ENDED_CODE)
    assert transport.closes == [(SESSION_ENDED_CODE, b"session ended")]
    await asyncio.wait_for(serving, 2)


class FakeWS:
    """Atrapa WebSocketResponse dla WsTransport: zadane ramki, potem koniec iteracji."""

    def __init__(self, *frames: aiohttp.WSMessage) -> None:
        self.closed = False
        self.close_code: int | None = None
        self.sent: list[str] = []
        self.closes: list[tuple[int, bytes]] = []
        self._frames = list(frames)

    async def send_str(self, data: str, compress: int | None = None) -> None:
        self.sent.append(data)

    async def close(self, *, code: int = 1000, message: bytes = b"") -> bool:
        self.closed = True
        self.close_code = code
        self.closes.append((code, message))
        return True

    def __aiter__(self) -> "FakeWS":
        return self

    async def __anext__(self) -> aiohttp.WSMessage:
        if not self._frames:
            raise StopAsyncIteration
        return self._frames.pop(0)


class SlowWS(FakeWS):
    """`send_str` jak aiohttp bez kompresji: wpis do bufora, potem czekanie na drain."""

    def __init__(self) -> None:
        super().__init__()
        self.drain = asyncio.Event()

    async def send_str(self, data: str, compress: int | None = None) -> None:
        self.sent.append(data)
        await self.drain.wait()


async def test_ws_transport_writes_before_first_suspension() -> None:
    """Kontrakt fail-closed: bajty w buforze, zanim `send_text` pierwszy raz odda sterowanie."""
    fake = SlowWS()
    transport = WsTransport(fake)  # type: ignore[arg-type]
    coro = transport.send_text("x")
    try:
        coro.send(None)  # jeden krok: do pierwszego zawieszenia (drain)
        assert fake.sent == ["x"]
    finally:
        coro.close()


async def test_ws_transport_maps_frames_and_close() -> None:
    fake = FakeWS(
        aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, "{}", None),
        aiohttp.WSMessage(aiohttp.WSMsgType.BINARY, b"\x01", None),
        aiohttp.WSMessage(aiohttp.WSMsgType.ERROR, ValueError("x"), None),
        aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, "[]", None),
    )
    transport = WsTransport(fake)  # type: ignore[arg-type]
    assert [item async for item in transport.receive()] == ["{}", b"\x01", "[]"]
    await transport.send_text("abc")
    assert fake.sent == ["abc"]
    await transport.close(4001, b"session ended")
    assert (transport.closed, transport.close_code) == (True, 4001)
    assert fake.closes == [(4001, b"session ended")]
    with pytest.raises(ConnectionError):
        await transport.send_text("po zamknięciu")
    assert fake.sent == ["abc"]
