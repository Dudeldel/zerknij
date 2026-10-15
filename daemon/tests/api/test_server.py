import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, cast

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient
from pydantic import BaseModel, ConfigDict

from tests.helpers.clock import FakeClock
from tests.helpers.wait import wait_until
from zerknij.api import clients, server
from zerknij.api.clients import (
    LOCKED_DURING_ACTION,
    SESSION_ENDED_CODE,
    ClientConnection,
    ClientHub,
)
from zerknij.api.server import STOP_MAX_S, ApiServer, build_app
from zerknij.api.transport import WsTransport
from zerknij.catalog import full_catalog
from zerknij.core.actions import ActionRegistry
from zerknij.core.db import Database
from zerknij.core.events import EventBus
from zerknij.core.privacy import PrivacyGate
from zerknij.core.store import StateStore
from zerknij.core.supervisor import STOP_TIMEOUT_S
from zerknij.sources.session_logic import SessionData, SessionStateName

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class EchoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class Mail(BaseModel):
    subject: str


async def echo(params: EchoParams) -> dict[str, Any]:
    return {"text": params.text}


@dataclass
class Harness:
    clock: FakeClock
    store: StateStore
    events: EventBus
    hub: ClientHub

    def session(self, state: SessionStateName) -> None:
        self.store.publish("session", SessionData(state=state, since=self.clock.now()))


@pytest.fixture
def harness() -> Harness:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    for name in ("session", "clock", "mail"):
        store.register(name)
    events = EventBus(clock)
    registry = ActionRegistry()
    registry.register("echo", EchoParams, echo)
    hub = ClientHub(
        store,
        events,
        PrivacyGate(show_counts=True, policy=full_catalog().privacy()),
        registry,
        version="test",
    )
    return Harness(clock, store, events, hub)


AiohttpClient = Callable[[aiohttp.web.Application], Awaitable[TestClient[Any, Any]]]


@pytest.fixture
async def client(aiohttp_client: AiohttpClient, harness: Harness) -> TestClient[Any, Any]:
    return await aiohttp_client(build_app(harness.hub, TOKEN))


async def connect(
    client: TestClient[Any, Any],
) -> tuple[aiohttp.ClientWebSocketResponse, dict[str, Any], dict[str, Any]]:
    ws = await client.ws_connect("/api/v1/ws", headers=AUTH)
    hello = await ws.receive_json(timeout=2)
    snapshot = await ws.receive_json(timeout=2)
    return ws, hello, snapshot


async def test_rejects_missing_or_wrong_token(client: TestClient[Any, Any]) -> None:
    assert (await client.get("/api/v1/state")).status == 401
    assert (await client.get("/api/v1/state?token=zly")).status == 401
    assert (await client.get(f"/api/v1/state?token={TOKEN}")).status == 200
    with pytest.raises(aiohttp.WSServerHandshakeError):
        await client.ws_connect("/api/v1/ws")


async def test_hello_and_snapshot(client: TestClient[Any, Any], harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    harness.store.publish("mail", Mail(subject="Faktura"))
    ws, hello, snapshot = await connect(client)
    assert hello == {
        "v": 1,
        "type": "hello",
        "protocol": 1,
        "daemon": "test",
        "topics": ["session", "clock", "mail"],
    }
    assert snapshot["type"] == "snapshot"
    assert snapshot["topics"]["mail"]["data"] == {"subject": "Faktura"}
    await ws.close()


async def test_topic_pushed_after_change(client: TestClient[Any, Any], harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    harness.store.publish("mail", Mail(subject="Nowy"))
    message = await ws.receive_json(timeout=2)
    assert message["type"] == "topic"
    assert message["name"] == "mail"
    assert message["state"]["status"] == "ok"
    assert message["state"]["data"] == {"subject": "Nowy"}
    await ws.close()


async def test_lock_redacts_and_rejects_actions(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    harness.session(SessionStateName.ACTIVE)
    harness.store.publish("mail", Mail(subject="Faktura"))
    ws, _, _ = await connect(client)
    harness.session(SessionStateName.LOCKED)
    snapshot = await ws.receive_json(timeout=2)
    assert snapshot["type"] == "snapshot"
    assert snapshot["topics"]["session"]["data"]["state"] == "locked"
    assert snapshot["topics"]["mail"]["status"] == "redacted"
    assert "Faktura" not in json.dumps(snapshot)
    harness.store.publish("mail", Mail(subject="Tajne"))
    pushed = await ws.receive_json(timeout=2)
    assert pushed["state"]["status"] == "redacted"
    assert "Tajne" not in json.dumps(pushed)
    await ws.send_json(
        {"v": 1, "type": "action", "id": "a1", "name": "echo", "params": {"text": "x"}}
    )
    result = await ws.receive_json(timeout=2)
    assert result == {
        "v": 1,
        "type": "action_result",
        "id": "a1",
        "ok": False,
        "result": None,
        "error": {"code": "locked", "message": "Komputer jest zablokowany"},
    }
    await ws.close()


async def test_session_never_read_is_treated_as_locked(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    harness.store.publish("mail", Mail(subject="Faktura"))
    ws, _, snapshot = await connect(client)
    assert snapshot["topics"]["mail"]["status"] == "redacted"
    await ws.close()


async def test_action_roundtrip(client: TestClient[Any, Any], harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    await ws.send_json({"type": "action", "id": "a2", "name": "echo", "params": {"text": "hej"}})
    result = await ws.receive_json(timeout=2)
    assert result["ok"] is True
    assert result["result"] == {"text": "hej"}
    await ws.close()


async def test_events_are_projected(client: TestClient[Any, Any], harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    harness.events.emit("new_item", {"topic": "mail", "id": "1", "title": "Faktura"})
    event = await ws.receive_json(timeout=2)
    assert event["type"] == "event"
    assert event["data"] == {"topic": "mail", "id": "1", "title": "Faktura"}
    harness.session(SessionStateName.LOCKED)
    assert (await ws.receive_json(timeout=2))["type"] == "snapshot"
    harness.events.emit("new_item", {"topic": "mail", "id": "2", "title": "Tajne"})
    event = await ws.receive_json(timeout=2)
    assert event["data"] == {"topic": "mail", "count": 1}
    await ws.close()


async def test_subscribe_filters_topics(client: TestClient[Any, Any], harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    await ws.send_json({"type": "subscribe", "topics": ["clock"]})
    snapshot = await ws.receive_json(timeout=2)
    assert set(snapshot["topics"]) == {"clock"}
    harness.store.publish("mail", Mail(subject="pominięty"))
    with pytest.raises(asyncio.TimeoutError):
        await ws.receive_json(timeout=0.1)
    harness.store.publish("clock", Mail(subject="10:21"))
    assert (await ws.receive_json(timeout=2))["name"] == "clock"
    await ws.close()


async def test_bad_message_gets_error(client: TestClient[Any, Any], harness: Harness) -> None:
    ws, _, _ = await connect(client)
    await ws.send_str("nie json")
    error = await ws.receive_json(timeout=2)
    assert error["type"] == "error"
    assert error["code"] == "bad_message"
    await ws.close()


async def test_close_all_sends_snapshot_then_4001(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    await harness.hub.close_all()
    assert (await ws.receive_json(timeout=2))["type"] == "snapshot"
    closing = await ws.receive(timeout=2)
    assert closing.type == aiohttp.WSMsgType.CLOSE
    assert closing.data == SESSION_ENDED_CODE


async def test_http_actions_map_errors_to_status(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    locked = await client.post("/api/v1/actions/echo", json={"text": "x"}, headers=AUTH)
    assert locked.status == 423
    assert (await locked.json())["error"]["code"] == "locked"
    harness.session(SessionStateName.ACTIVE)
    ok = await client.post("/api/v1/actions/echo", json={"text": "x"}, headers=AUTH)
    assert ok.status == 200
    assert await ok.json() == {"ok": True, "result": {"text": "x"}, "error": None}
    assert (await client.post("/api/v1/actions/nieznana", headers=AUTH)).status == 404
    assert (await client.post("/api/v1/actions/echo", json={}, headers=AUTH)).status == 400
    assert (await client.post("/api/v1/actions/echo", json=[1], headers=AUTH)).status == 400


async def test_http_state_is_projected(client: TestClient[Any, Any], harness: Harness) -> None:
    harness.session(SessionStateName.LOCKED)
    harness.store.publish("mail", Mail(subject="Faktura"))
    response = await client.get("/api/v1/state", headers=AUTH)
    body = await response.json()
    assert body["topics"]["mail"]["status"] == "redacted"
    assert "Faktura" not in json.dumps(body)


# --- Gate at send time (spec §6, task 17 review) ------------------------------------------

JSON_HEADERS = {**AUTH, "Content-Type": "application/json"}


class Empty(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass
class Gated:
    """Action `slow`: reports the start and finishes with a body only after `release`."""

    started: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)


@pytest.fixture
def gated(harness: Harness) -> Gated:
    gate = Gated()

    async def slow(_params: Empty) -> dict[str, Any]:
        gate.started.set()
        await gate.release.wait()
        return {"secret": "Tajny wynik"}

    harness.hub.registry.register("slow", Empty, slow)
    return gate


@dataclass
class Drain:
    """Slow client: the frame goes to the transport, then `send_str` waits like drain on a full
    TCP buffer. `writes` is the session state at the time each frame was written, and its body."""

    open: asyncio.Event = field(default_factory=asyncio.Event)
    writes: list[tuple[bool, str]] = field(default_factory=list)

    def written(self, needle: str) -> bool:
        return any(needle in data for _, data in self.writes)

    def written_while_locked(self, needle: str) -> list[str]:
        return [data for active, data in self.writes if not active and needle in data]


@pytest.fixture
def drain(monkeypatch: pytest.MonkeyPatch, harness: Harness) -> Drain:
    valve = Drain()
    valve.open.set()
    original = web.WebSocketResponse.send_str

    async def send_str(self: web.WebSocketResponse, data: str, compress: int | None = None) -> None:
        valve.writes.append((harness.hub.active(), data))
        await original(self, data, compress=compress)
        await valve.open.wait()

    monkeypatch.setattr(web.WebSocketResponse, "send_str", send_str)
    return valve


async def settle() -> None:
    """A few loop turns: woken forwarders reach waiting for the send lock."""
    for _ in range(5):
        await asyncio.sleep(0)


async def post_status(http: aiohttp.ClientSession, url: str) -> int:
    async with http.post(url, json={}) as response:
        return response.status


async def test_queued_event_is_projected_when_sent(
    client: TestClient[Any, Any], harness: Harness, drain: Drain
) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    drain.open.clear()
    harness.store.publish("mail", Mail(subject="Faktura"))
    await wait_until(lambda: drain.written("Faktura"))  # the topic forwarder holds the lock
    harness.events.emit("new_item", {"topic": "mail", "id": "2", "title": "Tajne"})
    await settle()  # the event waits in the queue for the send lock
    harness.session(SessionStateName.LOCKED)
    drain.open.set()
    messages = [await ws.receive_json(timeout=2) for _ in range(3)]
    assert [message["type"] for message in messages] == ["topic", "event", "snapshot"]
    assert messages[1]["data"] == {"topic": "mail", "count": 1}
    assert drain.written_while_locked("Tajne") == []
    await ws.close()


async def test_every_topic_in_batch_is_projected_when_sent(
    client: TestClient[Any, Any], harness: Harness, drain: Drain
) -> None:
    harness.store.register("jira")
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    drain.open.clear()
    harness.store.publish("mail", Mail(subject="Faktura"))
    harness.store.publish("jira", Mail(subject="Tajne"))  # the same subscription batch
    await wait_until(lambda: drain.written("Faktura"))
    harness.session(SessionStateName.LOCKED)
    drain.open.set()
    messages = [await ws.receive_json(timeout=2) for _ in range(3)]
    assert [(m["type"], m.get("name")) for m in messages] == [
        ("topic", "mail"),
        ("topic", "jira"),
        ("snapshot", None),
    ]
    assert messages[1]["state"]["status"] == "redacted"
    assert drain.written_while_locked("Tajne") == []
    await ws.close()


async def test_ws_never_negotiates_compression(client: TestClient[Any, Any]) -> None:
    # aiohttp compresses large frames in an executor: there would be an `await` between
    # the cast and the write.
    ws = await client.ws_connect("/api/v1/ws", headers=AUTH, compress=15)
    assert ws.compress == 0
    await ws.close()


async def test_ws_action_finished_after_lock_hides_result(
    client: TestClient[Any, Any], harness: Harness, gated: Gated
) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    await ws.send_json({"type": "action", "id": "a3", "name": "slow", "params": {}})
    await asyncio.wait_for(gated.started.wait(), 2)
    harness.session(SessionStateName.LOCKED)
    assert (await ws.receive_json(timeout=2))["type"] == "snapshot"
    gated.release.set()
    assert await ws.receive_json(timeout=2) == {
        "v": 1,
        "type": "action_result",
        "id": "a3",
        "ok": False,
        "result": None,
        "error": {"code": "locked", "message": LOCKED_DURING_ACTION},
    }
    await ws.close()


async def test_http_action_finished_after_lock_is_423(
    client: TestClient[Any, Any], harness: Harness, gated: Gated
) -> None:
    harness.session(SessionStateName.ACTIVE)
    pending = asyncio.create_task(client.post("/api/v1/actions/slow", json={}, headers=AUTH))
    await asyncio.wait_for(gated.started.wait(), 2)
    harness.session(SessionStateName.LOCKED)
    gated.release.set()
    response = await pending
    assert response.status == 423
    assert await response.json() == {
        "ok": False,
        "result": None,
        "error": {"code": "locked", "message": LOCKED_DURING_ACTION},
    }


@pytest.mark.parametrize("result", [[1, 2], {"value": object()}], ids=["list", "not-json"])
async def test_bad_action_result_gets_failed_reply(
    client: TestClient[Any, Any], harness: Harness, result: Any
) -> None:
    async def broken(_params: Empty) -> Any:
        return result

    harness.hub.registry.register("broken", Empty, broken)
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    await ws.send_json({"type": "action", "id": "a4", "name": "broken", "params": {}})
    reply = await ws.receive_json(timeout=2)
    assert (reply["id"], reply["ok"], reply["error"]["code"]) == ("a4", False, "failed")
    await ws.close()
    response = await client.post("/api/v1/actions/broken", json={}, headers=AUTH)
    assert response.status == 502
    assert (await response.json())["error"]["code"] == "failed"


class IdleWS:
    """WebSocketResponse stand-in: accepts sends, hands out the given frames, then waits forever."""

    def __init__(self, *frames: str) -> None:
        self.closed = False
        self.close_code: int | None = None
        self._frames = list(frames)

    async def send_str(self, data: str, compress: int | None = None) -> None:
        pass

    async def close(self, *, code: int = 1000, message: bytes = b"") -> bool:
        self.closed = True
        return True

    def __aiter__(self) -> "IdleWS":
        return self

    async def __anext__(self) -> aiohttp.WSMessage:
        if self._frames:
            return aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, self._frames.pop(0), None)
        await asyncio.Event().wait()
        raise StopAsyncIteration


async def test_serve_cancelled_twice_still_closes_subscriptions(harness: Harness) -> None:
    started, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def stubborn(_params: Empty) -> dict[str, Any]:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cleaning.set()
            await release.wait()  # cleanup after cancellation (e.g. a macro subprocess)
            raise
        return {}

    harness.hub.registry.register("stubborn", Empty, stubborn)
    harness.session(SessionStateName.ACTIVE)
    frame = json.dumps({"type": "action", "id": "s1", "name": "stubborn", "params": {}})
    connection = ClientConnection(
        harness.hub, WsTransport(cast(web.WebSocketResponse, IdleWS(frame)))
    )
    serving = asyncio.create_task(connection.serve())
    await asyncio.wait_for(started.wait(), 2)
    serving.cancel()  # disconnect: `serve` waits in `gather` for the action cleanup
    await asyncio.wait_for(cleaning.wait(), 2)
    serving.cancel()  # second cancellation (server stop) during `gather`
    with pytest.raises(asyncio.CancelledError):
        await serving
    release.set()
    assert harness.store._subscriptions == []
    assert harness.events._subscriptions == []


async def test_failed_forwarder_closes_connection(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    harness.events.emit("custom", {"value": object()})  # not JSON: the event forwarder dies
    closing = await ws.receive(timeout=2)
    assert closing.type == aiohttp.WSMsgType.CLOSE
    assert closing.data == aiohttp.WSCloseCode.INTERNAL_ERROR


# --- Shutdown (spec §6, §11) ---------------------------------------------------------------


async def received_until_quiet(ws: aiohttp.ClientWebSocketResponse) -> list[str]:
    kinds: list[str] = []
    with contextlib.suppress(asyncio.TimeoutError):
        while True:
            message = await ws.receive(timeout=0.2)
            if message.type != aiohttp.WSMsgType.TEXT:
                kinds.append(f"{message.type.name}:{message.data}")
                break
            kinds.append(json.loads(message.data)["type"])
    return kinds


async def test_close_all_hides_content_even_while_active(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    harness.session(SessionStateName.ACTIVE)
    harness.store.publish("mail", Mail(subject="Faktura"))
    ws, _, _ = await connect(client)
    await harness.hub.close_all()
    snapshot = await ws.receive_json(timeout=2)
    assert snapshot["topics"]["mail"]["status"] == "redacted"
    assert "Faktura" not in json.dumps(snapshot)
    assert (await ws.receive(timeout=2)).data == SESSION_ENDED_CODE


async def test_close_all_sends_nothing_between_last_snapshot_and_4001(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    # Like Daemon.stop: `logging_out` and the event, then close_all right away, without
    # yielding the loop.
    harness.session(SessionStateName.LOGGING_OUT)
    harness.events.emit("session.changed", {"state": "logging_out"})
    await harness.hub.close_all()
    assert await received_until_quiet(ws) == ["snapshot", f"CLOSE:{SESSION_ENDED_CODE}"]


async def test_close_all_does_not_wait_for_stuck_client(
    client: TestClient[Any, Any], harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(clients, "CLOSE_ALL_TIMEOUT_S", 0.1)
    release = asyncio.Event()
    stuck: list[web.WebSocketResponse] = []
    original = web.WebSocketResponse.send_str

    async def send_str(self: web.WebSocketResponse, data: str, compress: int | None = None) -> None:
        await original(self, data, compress=compress)
        if "Zator" in data and not stuck:  # the first client stops receiving
            stuck.append(self)
            await release.wait()

    monkeypatch.setattr(web.WebSocketResponse, "send_str", send_str)
    harness.session(SessionStateName.ACTIVE)
    first, _, _ = await connect(client)
    second, _, _ = await connect(client)
    harness.store.publish("mail", Mail(subject="Zator"))
    assert (await first.receive_json(timeout=2))["name"] == "mail"
    assert (await second.receive_json(timeout=2))["name"] == "mail"
    await asyncio.wait_for(harness.hub.close_all(), 1)
    outcomes = sorted([await received_until_quiet(first), await received_until_quiet(second)])
    assert outcomes == [[], ["snapshot", f"CLOSE:{SESSION_ENDED_CODE}"]]
    release.set()
    await first.close()
    await second.close()


async def test_connection_after_close_all_gets_4001_without_content(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    harness.session(SessionStateName.ACTIVE)
    harness.store.publish("mail", Mail(subject="Faktura"))
    await harness.hub.close_all()
    ws = await client.ws_connect("/api/v1/ws", headers=AUTH)
    closing = await ws.receive(timeout=2)
    assert closing.type == aiohttp.WSMsgType.CLOSE
    assert closing.data == SESSION_ENDED_CODE


async def test_stop_does_not_wait_for_inflight_http_action(
    harness: Harness, gated: Gated, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "SHUTDOWN_TIMEOUT_S", 0.05)
    api = ApiServer(harness.hub, host="127.0.0.1", port=0, token=TOKEN)
    await api.start()
    harness.session(SessionStateName.ACTIVE)
    url = f"http://127.0.0.1:{api.bound_port}/api/v1/actions/slow"
    async with aiohttp.ClientSession(headers=AUTH) as http:
        pending = asyncio.create_task(post_status(http, url))
        await asyncio.wait_for(gated.started.wait(), 2)
        await asyncio.wait_for(api.stop(), 1)
        with pytest.raises(aiohttp.ServerDisconnectedError):
            await pending


def test_stop_budget_fits_spec() -> None:
    # Spec §11: whole shutdown within 5 s; headroom for http.aclose and db.close.
    assert STOP_MAX_S + STOP_TIMEOUT_S <= 4.5


# --- POST /api/v1/actions body (spec §6, §5.1) -----------------------------------------------


@pytest.mark.parametrize("body", [b"{zly", b"[1]", b"\xff"], ids=["json", "not-object", "utf8"])
async def test_http_action_while_locked_is_locked_whatever_the_body(
    client: TestClient[Any, Any], harness: Harness, body: bytes
) -> None:
    harness.session(SessionStateName.LOCKED)
    response = await client.post("/api/v1/actions/echo", data=body, headers=JSON_HEADERS)
    assert response.status == 423
    assert (await response.json())["error"]["code"] == "locked"


@pytest.mark.parametrize(
    "body", [b"\xff\xfe{", b"[" * 100_000 + b"]" * 100_000], ids=["not-utf8", "too-deep"]
)
async def test_http_malformed_body_is_bad_message(
    client: TestClient[Any, Any], harness: Harness, body: bytes
) -> None:
    harness.session(SessionStateName.ACTIVE)
    response = await client.post("/api/v1/actions/echo", data=body, headers=JSON_HEADERS)
    assert response.status == 400
    assert (await response.json())["error"]["code"] == "bad_message"


async def test_http_body_is_utf8_whatever_the_charset(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    harness.session(SessionStateName.ACTIVE)
    headers = {**AUTH, "Content-Type": "application/json; charset=nieznany"}
    body = json.dumps({"text": "zażółć"}).encode()
    response = await client.post("/api/v1/actions/echo", data=body, headers=headers)
    assert response.status == 200
    assert (await response.json())["result"] == {"text": "zażółć"}
