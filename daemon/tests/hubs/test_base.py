import asyncio
import gc
import io
import json
import logging
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import aiohttp
import pytest
import structlog
from aiohttp import WSCloseCode, WSMsgType, web
from aiohttp.test_utils import TestClient

from tests.helpers.clock import FakeClock
from tests.helpers.extension import RecordingHub, connect_extension, next_json
from tests.helpers.wait import wait_until
from zerknij.api.auth import auth_middleware
from zerknij.core.actions import ActionError
from zerknij.hubs import base
from zerknij.hubs.base import (
    ExtensionCommandFailed,
    ExtensionHub,
    ExtensionTimeout,
    ExtensionUnavailable,
    to_action_error,
)
from zerknij.hubs.protocol import BAD_HELLO_CODE, MAX_MESSAGE_BYTES, REPLACED_CODE
from zerknij.logging_setup import HANDLER_NAME, configure_logging
from zerknij.sources.health import ExtensionHealth

TOKEN = "t" * 40
SECRET = "SEKRET"

AiohttpClient = Callable[[web.Application], Awaitable[TestClient[Any, Any]]]


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def hub(clock: FakeClock) -> RecordingHub:
    return RecordingHub(clock)


def make_app(*hubs: ExtensionHub) -> web.Application:
    app = web.Application(middlewares=[auth_middleware(TOKEN)])
    for item in hubs:
        app.add_routes(item.routes())
    return app


@pytest.fixture
async def client(aiohttp_client: AiohttpClient, hub: RecordingHub) -> TestClient[Any, Any]:
    return await aiohttp_client(make_app(hub))


def base_url(client: TestClient[Any, Any]) -> str:
    return f"http://{client.host}:{client.port}"


async def connect(
    client: TestClient[Any, Any], *, version: str = "0.1.0", name: str = "test"
) -> tuple[aiohttp.ClientWebSocketResponse, dict[str, Any]]:
    return await connect_extension(
        client.session, base_url(client), name, token=TOKEN, version=version
    )


async def raw_connect(
    client: TestClient[Any, Any], *, autoping: bool = True
) -> aiohttp.ClientWebSocketResponse:
    return await client.session.ws_connect(
        f"{base_url(client)}/ext/test", params={"token": TOKEN}, autoping=autoping
    )


async def expect_close(ws: aiohttp.ClientWebSocketResponse) -> aiohttp.WSMessage:
    """The next message is a close (without any text frame before it)."""
    message = await ws.receive(timeout=2.0)
    assert message.type == WSMsgType.CLOSE, message
    return message


@pytest.fixture
def journal() -> Iterator[io.StringIO]:
    """Production log configuration at DEBUG; buffer with the daemon handler's JSON lines."""
    root = logging.getLogger()
    root_level = root.level
    quiet = {name: logging.getLogger(name).level for name in ("httpx", "httpcore", "aiohttp")}
    configure_logging("DEBUG")
    structlog.configure(cache_logger_on_first_use=False)
    buffer = io.StringIO()
    [handler] = [h for h in root.handlers if h.get_name() == HANDLER_NAME]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(buffer)
    yield buffer
    structlog.reset_defaults()
    for old in [h for h in root.handlers if h.get_name() == HANDLER_NAME]:
        root.removeHandler(old)
    root.setLevel(root_level)
    for name, level in quiet.items():
        logging.getLogger(name).setLevel(level)


def entries(journal: io.StringIO, event: str | None = None) -> list[dict[str, Any]]:
    lines = [json.loads(line) for line in journal.getvalue().splitlines()]
    return [line for line in lines if event is None or line["event"] == event]


@pytest.fixture
async def loop_errors() -> list[dict[str, Any]]:
    """Exceptions reported by the loop (incl. "Future exception was never retrieved")."""
    errors: list[dict[str, Any]] = []
    asyncio.get_running_loop().set_exception_handler(lambda _loop, context: errors.append(context))
    return errors


def assert_no_loop_errors(errors: list[dict[str, Any]]) -> None:
    gc.collect()
    assert errors == []


# --- constructor and routes ---


@pytest.mark.parametrize("name", ["", "Test", "te-st", "t1", "a" * 33])
def test_rejects_bad_name(clock: FakeClock, name: str) -> None:
    with pytest.raises(ValueError):
        ExtensionHub(name=name, label="X", clock=clock)


def test_routes(hub: RecordingHub) -> None:
    [route] = hub.routes()
    assert isinstance(route, web.RouteDef)
    assert (route.method, route.path) == ("GET", "/ext/test")


def test_health_before_first_connection(clock: FakeClock) -> None:
    start = clock.now()
    hub = RecordingHub(clock)
    clock.advance(10)
    assert hub.health() == ExtensionHealth(connected=False, version=None, since=start)
    assert hub.connected is False
    assert hub.pending_requests == 0


# --- token ---


async def test_requires_token(client: TestClient[Any, Any], hub: RecordingHub) -> None:
    assert (await client.get("/ext/test")).status == 401
    assert (await client.get("/ext/test?token=zly")).status == 401
    for params in ({}, {"token": "zly"}):
        with pytest.raises(aiohttp.WSServerHandshakeError) as caught:
            await client.session.ws_connect(f"{base_url(client)}/ext/test", params=params)
        assert caught.value.status == 401
    assert hub.connected is False


# --- hello ---


async def test_hello_sends_config_and_connects(
    client: TestClient[Any, Any], hub: RecordingHub, clock: FakeClock, journal: io.StringIO
) -> None:
    subscription = hub.subscribe()
    await subscription.wait()  # a new subscription is dirty
    waiter = asyncio.create_task(subscription.wait())
    await asyncio.sleep(0.01)
    assert not waiter.done()
    clock.advance(5)

    ws, config = await connect(client)

    assert config == {"answer": 42, "v": 1, "type": "config"}
    assert hub.connected is True
    assert hub.health() == ExtensionHealth(connected=True, version="0.1.0", since=clock.now())
    assert hub.connected_calls == [None]
    await asyncio.wait_for(waiter, 1)
    [entry] = entries(journal, "ext_connected")
    assert (entry["ext"], entry["version"]) == ("test", "0.1.0")
    await ws.close()


async def test_config_cannot_override_v_and_type(
    aiohttp_client: AiohttpClient, clock: FakeClock
) -> None:
    class Overriding(RecordingHub):
        def config_payload(self) -> dict[str, Any]:
            return {"v": 9, "type": "zly", "watch": []}

    hub = Overriding(clock)
    client = await aiohttp_client(make_app(hub))
    ws, config = await connect(client)
    assert config == {"watch": [], "v": 1, "type": "config"}
    await ws.close()


HELLO = {"v": 1, "type": "hello", "ext": "test", "version": "0.1.0"}


@pytest.mark.parametrize(
    ("frame", "reason"),
    [
        ({**HELLO, "ext": "inne"}, "ext"),
        ({**HELLO, "v": 2}, "version"),
        ({key: value for key, value in HELLO.items() if key != "version"}, "fields"),
        ({**HELLO, "version": "1 0"}, "fields"),
        ({**HELLO, "version": "1" * 33}, "fields"),
        ({**HELLO, "version": 1}, "fields"),
        ({**HELLO, "type": "ping"}, "type"),
        ({**HELLO, "type": "Zły"}, "type"),
        (["hello"], "not_object"),
        ("nie json", "json"),
        (b"\x00binarne", "binary"),
    ],
)
async def test_bad_hello(
    client: TestClient[Any, Any],
    hub: RecordingHub,
    journal: io.StringIO,
    frame: Any,
    reason: str,
) -> None:
    subscription = hub.subscribe()
    await subscription.wait()
    ws = await raw_connect(client)
    if isinstance(frame, bytes):
        await ws.send_bytes(frame)
    elif isinstance(frame, str):
        await ws.send_str(frame)
    else:
        await ws.send_json(frame)

    message = await expect_close(ws)

    assert message.data == BAD_HELLO_CODE
    assert message.extra == "bad hello"
    assert hub.health().connected is False
    assert hub.health().version is None
    assert hub.connected_calls == []
    [entry] = entries(journal, "ext_bad_hello")
    assert (entry["ext"], entry["reason"]) == ("test", reason)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(subscription.wait(), 0.05)


async def test_hello_timeout(
    client: TestClient[Any, Any],
    hub: RecordingHub,
    journal: io.StringIO,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(base, "HELLO_TIMEOUT_S", 0.05)
    ws = await raw_connect(client)
    message = await expect_close(ws)
    assert message.data == BAD_HELLO_CODE
    assert hub.connected is False
    [entry] = entries(journal, "ext_bad_hello")
    assert entry["reason"] == "timeout"


async def test_bad_hello_content_not_logged(
    client: TestClient[Any, Any], journal: io.StringIO
) -> None:
    frames = [
        {**HELLO, "ext": SECRET},
        {**HELLO, "version": SECRET + " !"},
        {**HELLO, "version": [SECRET]},
        {**HELLO, "type": SECRET},
        f'{{"v":1,"type":"hello","{SECRET}',
        [SECRET],
    ]
    for frame in frames:
        ws = await raw_connect(client)
        if isinstance(frame, str):
            await ws.send_str(frame)
        else:
            await ws.send_json(frame)
        assert (await expect_close(ws)).data == BAD_HELLO_CODE
    assert len(entries(journal, "ext_bad_hello")) == len(frames)
    assert SECRET not in journal.getvalue()


# --- connection replacement (Review Focus 3) ---


async def test_frames_from_replaced_connection_are_dropped(
    client: TestClient[Any, Any],
    hub: RecordingHub,
    journal: io.StringIO,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = ExtensionHub._close_replaced

    async def slow_close(self: ExtensionHub, connection: Any) -> None:
        await asyncio.sleep(0.1)  # the old connection still receives frames for a moment
        await original(self, connection)

    monkeypatch.setattr(ExtensionHub, "_close_replaced", slow_close)
    first, _ = await connect(client)
    second, _ = await connect(client, version="0.2.0")
    await first.send_json({"v": 1, "type": "tabs", "tabs": [{"title": SECRET}]})
    await first.send_json({"v": 1, "type": "event", "kind": "meet_joined", "data": {}})
    await wait_until(lambda: len(entries(journal, "ext_stale_frame")) == 2)
    assert hub.messages == []
    assert hub.events == []
    assert all(entry["ext"] == "test" for entry in entries(journal, "ext_stale_frame"))
    assert (await expect_close(first)).data == REPLACED_CODE
    await second.send_json({"v": 1, "type": "tabs", "tabs": []})
    await wait_until(lambda: hub.messages == [("tabs", {"tabs": []})])
    await second.close()
    assert SECRET not in journal.getvalue()


async def test_new_connection_replaces_old(
    client: TestClient[Any, Any], hub: RecordingHub, journal: io.StringIO
) -> None:
    first, _ = await connect(client, version="0.1.0")
    second, config = await connect(client, version="0.2.0")
    assert config["type"] == "config"

    message = await expect_close(first)
    assert message.data == REPLACED_CODE
    assert message.extra == "replaced"
    await wait_until(lambda: hub.finished_handlers == 1)  # the old `finally` is behind us

    assert hub.health().connected is True
    assert hub.health().version == "0.2.0"
    assert hub.disconnected_calls == []
    assert hub.connected_calls == [None, None]
    assert len(entries(journal, "ext_replaced")) == 1
    assert entries(journal, "ext_disconnected") == []

    # The new connection works.
    task = asyncio.create_task(hub.request("echo", timeout_s=1))
    command = await next_json(second)
    await second.send_json({"v": 1, "type": "cmd_result", "id": command["id"], "ok": True})
    assert await task == {}
    await second.close()


# --- request ---


async def test_request_roundtrip(client: TestClient[Any, Any], hub: RecordingHub) -> None:
    ws, _ = await connect(client)
    task = asyncio.create_task(hub.request("echo", {"a": 1}, timeout_s=1))
    command = await next_json(ws)
    assert command == {"v": 1, "type": "cmd", "id": "d1", "name": "echo", "params": {"a": 1}}
    assert hub.pending_requests == 1
    await ws.send_json({"v": 1, "type": "cmd_result", "id": "d1", "ok": True, "result": {"b": 2}})
    assert await task == {"b": 2}
    assert hub.pending_requests == 0

    task = asyncio.create_task(hub.request("echo", timeout_s=1))
    command = await next_json(ws)
    assert command == {"v": 1, "type": "cmd", "id": "d2", "name": "echo", "params": {}}
    await ws.send_json({"v": 1, "type": "cmd_result", "id": "d2", "ok": True, "result": None})
    assert await task == {}
    await ws.close()


async def test_concurrent_requests_answered_in_reverse(
    client: TestClient[Any, Any], hub: RecordingHub
) -> None:
    ws, _ = await connect(client)
    first = asyncio.create_task(hub.request("echo", {"n": 1}, timeout_s=1))
    second = asyncio.create_task(hub.request("echo", {"n": 2}, timeout_s=1))
    commands = [await next_json(ws), await next_json(ws)]
    for command in reversed(commands):
        result = {"n": command["params"]["n"]}
        await ws.send_json(
            {"v": 1, "type": "cmd_result", "id": command["id"], "ok": True, "result": result}
        )
    assert await first == {"n": 1}
    assert await second == {"n": 2}
    assert hub.pending_requests == 0
    await ws.close()


async def test_request_without_connection(hub: RecordingHub) -> None:
    with pytest.raises(ExtensionUnavailable) as caught:
        await hub.request("echo", timeout_s=1)
    assert caught.value.message == "Test: rozszerzenie niepołączone"
    assert str(caught.value) == "Test: rozszerzenie niepołączone"
    assert hub.pending_requests == 0


@pytest.mark.parametrize("cmd", ["", "Echo", "echo!", "a" * 33, "echo\n"])
async def test_request_rejects_bad_command_name(hub: RecordingHub, cmd: str) -> None:
    with pytest.raises(ValueError):
        await hub.request(cmd, timeout_s=1)


async def test_request_timeout_then_late_result(
    client: TestClient[Any, Any],
    hub: RecordingHub,
    journal: io.StringIO,
    loop_errors: list[dict[str, Any]],
) -> None:
    ws, _ = await connect(client)
    with pytest.raises(ExtensionTimeout) as caught:
        await hub.request("echo", timeout_s=0.05)
    assert caught.value.message == "Test: brak odpowiedzi rozszerzenia w 0.05 s"
    assert hub.pending_requests == 0
    assert (await next_json(ws))["id"] == "d1"

    await ws.send_json({"v": 1, "type": "cmd_result", "id": "d1", "ok": True, "result": {}})
    await wait_until(lambda: len(entries(journal, "ext_unexpected_result")) == 1)
    assert "d1" not in json.dumps(entries(journal, "ext_unexpected_result"))

    task = asyncio.create_task(hub.request("echo", timeout_s=1))
    command = await next_json(ws)
    assert command["id"] == "d2"
    await ws.send_json({"v": 1, "type": "cmd_result", "id": "d2", "ok": True, "result": {"x": 1}})
    assert await task == {"x": 1}
    assert hub.connected is True
    await ws.close()
    assert_no_loop_errors(loop_errors)


async def test_duplicate_result_is_unexpected(
    client: TestClient[Any, Any], hub: RecordingHub, journal: io.StringIO
) -> None:
    ws, _ = await connect(client)
    task = asyncio.create_task(hub.request("echo", timeout_s=1))
    await next_json(ws)
    reply = {"v": 1, "type": "cmd_result", "id": "d1", "ok": True}
    await ws.send_json(reply)
    await ws.send_json(reply)
    await ws.send_json({**reply, "id": "d99"})
    assert await task == {}
    await wait_until(lambda: len(entries(journal, "ext_unexpected_result")) == 2)
    await ws.close()


async def test_disconnect_during_request(
    client: TestClient[Any, Any],
    hub: RecordingHub,
    clock: FakeClock,
    journal: io.StringIO,
    loop_errors: list[dict[str, Any]],
) -> None:
    ws, _ = await connect(client)
    task = asyncio.create_task(hub.request("echo", timeout_s=2))
    await next_json(ws)
    clock.advance(30)
    await ws.close()
    with pytest.raises(ExtensionUnavailable) as caught:
        await task
    assert caught.value.message == "Test: rozszerzenie rozłączyło się w trakcie komendy"
    assert hub.pending_requests == 0
    await wait_until(lambda: hub.disconnected_calls == [None])
    assert hub.health() == ExtensionHealth(connected=False, version="0.1.0", since=clock.now())
    [entry] = entries(journal, "ext_disconnected")
    assert (entry["ext"], entry["code"]) == ("test", WSCloseCode.OK)
    assert_no_loop_errors(loop_errors)


async def test_replace_during_request(
    client: TestClient[Any, Any], hub: RecordingHub, loop_errors: list[dict[str, Any]]
) -> None:
    first, _ = await connect(client)
    task = asyncio.create_task(hub.request("echo", timeout_s=2))
    await next_json(first)
    second, _ = await connect(client)
    with pytest.raises(ExtensionUnavailable):
        await task
    assert hub.pending_requests == 0
    assert (await expect_close(first)).data == REPLACED_CODE
    await second.close()
    assert_no_loop_errors(loop_errors)


async def test_cancelled_caller_leaves_no_pending(
    client: TestClient[Any, Any], hub: RecordingHub, loop_errors: list[dict[str, Any]]
) -> None:
    ws, _ = await connect(client)
    task = asyncio.create_task(hub.request("echo", timeout_s=2))
    await next_json(ws)
    assert hub.pending_requests == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert hub.pending_requests == 0
    # A late response to a cancelled command and a disconnect do not raise loop exceptions.
    await ws.send_json({"v": 1, "type": "cmd_result", "id": "d1", "ok": True})
    await ws.close()
    await wait_until(lambda: not hub.connected)
    assert_no_loop_errors(loop_errors)


async def test_caller_cancelled_right_after_failure_leaves_no_loop_error(
    client: TestClient[Any, Any], hub: RecordingHub, loop_errors: list[dict[str, Any]]
) -> None:
    ws, _ = await connect(client)
    task = asyncio.create_task(hub.request("echo", timeout_s=2))
    await next_json(ws)
    # `close()` resolves the pending command synchronously (eager_start), and the caller
    # gets cancelled before it can collect the result.
    loop = asyncio.get_running_loop()
    closing = asyncio.Task(hub.close(), loop=loop, eager_start=True)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await ws.receive(timeout=2.0)
    await closing
    del task
    assert hub.pending_requests == 0
    assert_no_loop_errors(loop_errors)


async def test_command_failure(
    client: TestClient[Any, Any], hub: RecordingHub, journal: io.StringIO
) -> None:
    ws, _ = await connect(client)
    cases: list[tuple[dict[str, Any], str]] = [
        ({"error": {"code": "no_tab", "message": SECRET}}, "no_tab"),
        ({"error": {"code": "no_tab", "message": None}}, "no_tab"),
        ({"error": {"code": "no_tab", "message": {"x": SECRET}}}, "no_tab"),
        ({"error": {"code": "Zły kod!", "message": SECRET}}, "unknown"),
        ({}, "unknown"),
    ]
    for extra, code in cases:
        task = asyncio.create_task(hub.request("echo", timeout_s=1))
        command = await next_json(ws)
        await ws.send_json(
            {"v": 1, "type": "cmd_result", "id": command["id"], "ok": False, **extra}
        )
        with pytest.raises(ExtensionCommandFailed) as caught:
            await task
        assert caught.value.code == code
        assert caught.value.message == f"Test: komenda echo nie powiodła się ({code})"
        assert SECRET not in str(caught.value)
    await ws.close()
    assert SECRET not in journal.getvalue()


def test_to_action_error() -> None:
    cases: list[tuple[base.ExtensionError, str]] = [
        (ExtensionUnavailable("Test: rozszerzenie niepołączone"), "unavailable"),
        (ExtensionTimeout("Test: brak odpowiedzi rozszerzenia w 1 s"), "timeout"),
        (ExtensionCommandFailed("Test: komenda echo nie powiodła się (x)", code="x"), "failed"),
    ]
    for exc, code in cases:
        error = to_action_error(exc)
        assert isinstance(error, ActionError)
        assert (error.code, error.message) == (code, exc.message)


# --- receive loop and content in logs (Review Focus 1) ---


async def test_messages_go_to_subclass_and_content_is_never_logged(
    client: TestClient[Any, Any], hub: RecordingHub, journal: io.StringIO
) -> None:
    ws, _ = await connect(client)
    await ws.send_json({"v": 1, "type": "tabs", "tabs": [{"title": SECRET}]})
    await wait_until(lambda: len(hub.messages) == 1)
    assert hub.messages == [("tabs", {"tabs": [{"title": SECRET}]})]

    hub.fail_with = RuntimeError(SECRET)
    await ws.send_json({"v": 1, "type": "tabs", "tabs": [{"title": SECRET}]})
    await wait_until(lambda: len(entries(journal, "ext_handler_failed")) == 1)
    [failed] = entries(journal, "ext_handler_failed")
    assert (failed["type"], failed["error"]) == ("tabs", "RuntimeError")
    hub.fail_with = None

    bad_frames = [
        f"{{{SECRET}",
        json.dumps([SECRET]),
        json.dumps({"v": 1, "type": "cmd_result", "id": SECRET}),
        json.dumps({"v": 1, "type": "cmd_result", "id": SECRET, "ok": SECRET}),
        json.dumps({"v": 1, "type": "event", "kind": "Zły", "data": {"x": SECRET}}),
        json.dumps({"v": 1, "type": "event", "kind": "ok", "data": SECRET}),
        json.dumps({"v": 1, "type": SECRET, "x": SECRET}),
        json.dumps({"v": 2, "type": "tabs", "x": SECRET}),
        json.dumps({"v": 1, "type": "hello", "ext": SECRET, "version": SECRET}),
    ]
    for frame in bad_frames:
        await ws.send_str(frame)
    await ws.send_bytes(SECRET.encode())
    await ws.send_json({"v": 1, "type": "ping"})

    task = asyncio.create_task(hub.request("echo", timeout_s=1))
    command = await next_json(ws)
    await ws.send_json({"v": 1, "type": "cmd_result", "id": command["id"], "ok": True})
    assert await task == {}
    assert hub.connected is True
    assert hub.messages == [("tabs", {"tabs": [{"title": SECRET}]})]

    bad = entries(journal, "ext_bad_frame")
    assert len(bad) == len(bad_frames)  # hello after hello is not a bad frame
    assert {entry["reason"] for entry in bad} == {
        "json",
        "not_object",
        "fields",
        "kind",
        "type",
        "version",
        "binary",
    }
    assert all(isinstance(entry["bytes"], int) for entry in bad)
    assert len(entries(journal, "ext_duplicate_hello")) == 1
    await ws.close()
    assert SECRET not in journal.getvalue()


async def test_event_goes_to_subclass(client: TestClient[Any, Any], hub: RecordingHub) -> None:
    ws, _ = await connect(client)
    await ws.send_json({"v": 1, "type": "event", "kind": "meet_joined", "data": {"x": 1}})
    await ws.send_json({"v": 1, "type": "event", "kind": "meet_left"})
    await wait_until(lambda: len(hub.events) == 2)
    assert hub.events == [("meet_joined", {"x": 1}), ("meet_left", {})]
    await ws.close()


async def test_base_hub_logs_ignored_messages(
    aiohttp_client: AiohttpClient, clock: FakeClock, journal: io.StringIO
) -> None:
    hub = ExtensionHub(name="plain", label="Plain", clock=clock)
    client = await aiohttp_client(make_app(hub))
    ws, config = await connect(client, name="plain")
    assert config == {"v": 1, "type": "config"}
    await ws.send_json({"v": 1, "type": "tabs", "tabs": [{"title": SECRET}]})
    await ws.send_json({"v": 1, "type": "event", "kind": "meet_joined", "data": {"x": SECRET}})
    await wait_until(lambda: len(entries(journal, "ext_event_ignored")) == 1)
    [ignored] = entries(journal, "ext_message_ignored")
    assert (ignored["ext"], ignored["type"]) == ("plain", "tabs")
    await ws.close()
    assert SECRET not in journal.getvalue()


async def test_lone_surrogates_reach_subclass_replaced(
    client: TestClient[Any, Any], hub: RecordingHub
) -> None:
    ws, _ = await connect(client)
    await ws.send_str('{"v":1,"type":"tabs","title":"a\\ud83db"}')
    await wait_until(lambda: len(hub.messages) == 1)
    assert hub.messages == [("tabs", {"title": "a�b"})]
    await ws.close()


async def test_too_big_frame_disconnects(client: TestClient[Any, Any], hub: RecordingHub) -> None:
    ws, _ = await connect(client)
    await ws.send_str("x" * (MAX_MESSAGE_BYTES + 1))
    message = await expect_close(ws)
    assert message.data == WSCloseCode.MESSAGE_TOO_BIG
    await wait_until(lambda: not hub.connected)
    assert hub.health().connected is False
    assert hub.disconnected_calls == [None]


async def test_missing_pong_disconnects(
    client: TestClient[Any, Any], hub: RecordingHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(base, "HEARTBEAT_S", 0.05)
    ws = await raw_connect(client, autoping=False)
    await ws.send_json(HELLO)
    assert (await next_json(ws))["type"] == "config"
    assert hub.connected is True
    await wait_until(lambda: not hub.connected)
    assert hub.disconnected_calls == [None]
    await ws.close()


# --- close() ---


async def test_close(
    client: TestClient[Any, Any], hub: RecordingHub, loop_errors: list[dict[str, Any]]
) -> None:
    ws, _ = await connect(client)
    task = asyncio.create_task(hub.request("echo", timeout_s=2))
    await next_json(ws)
    receiving = asyncio.create_task(ws.receive(timeout=2.0))

    await hub.close()

    message = await receiving
    assert message.type == WSMsgType.CLOSE
    assert (message.data, message.extra) == (WSCloseCode.GOING_AWAY, "daemon stopping")
    with pytest.raises(ExtensionUnavailable):
        await task
    assert hub.pending_requests == 0
    await wait_until(lambda: not hub.connected)

    late = await raw_connect(client)
    message = await expect_close(late)
    assert (message.data, message.extra) == (WSCloseCode.GOING_AWAY, "daemon stopping")
    assert hub.connected_calls == [None]

    await hub.close()  # idempotent
    assert_no_loop_errors(loop_errors)


async def test_request_during_close_sends_nothing(
    client: TestClient[Any, Any], hub: RecordingHub
) -> None:
    ws, _ = await connect(client)
    loop = asyncio.get_running_loop()
    closing = asyncio.Task(hub.close(), loop=loop, eager_start=True)
    with pytest.raises(ExtensionUnavailable) as caught:
        await hub.request("echo", timeout_s=1)
    assert caught.value.message == "Test: rozszerzenie niepołączone"
    assert hub.pending_requests == 0
    assert (await expect_close(ws)).data == WSCloseCode.GOING_AWAY  # without a `cmd` frame
    await closing


async def test_close_without_connections(hub: RecordingHub) -> None:
    await hub.close()
    await hub.close()
    with pytest.raises(ExtensionUnavailable):
        await hub.request("echo", timeout_s=1)


async def test_hello_after_close_is_rejected(
    client: TestClient[Any, Any], hub: RecordingHub
) -> None:
    ws = await raw_connect(client)
    await asyncio.sleep(0.02)
    await hub.close()
    message = await expect_close(ws)
    assert message.data == WSCloseCode.GOING_AWAY
    assert hub.connected is False
    assert hub.connected_calls == []


async def test_close_returns_when_extension_does_not_answer(
    client: TestClient[Any, Any],
    hub: RecordingHub,
    journal: io.StringIO,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws, _ = await connect(client)
    # After connecting: the socket keeps the aiohttp 1 s limit, the hub's `close()` limit is 0.1 s.
    # A close that does not finish on its own (e.g. a clogged send buffer) hangs longer than both.
    monkeypatch.setattr(base, "CLOSE_TIMEOUT_S", 0.1)
    hanging = asyncio.Event()

    async def hang(self: Any, code: int, message: bytes) -> None:
        await hanging.wait()

    monkeypatch.setattr(base._Connection, "close", hang)
    loop = asyncio.get_running_loop()
    started = loop.time()
    await hub.close()
    assert loop.time() - started < 0.5
    assert len(entries(journal, "ext_close_timeout")) == 1
    await ws.close()
    await wait_until(lambda: not hub.connected)


# --- wait_connected ---


async def test_wait_connected(client: TestClient[Any, Any], hub: RecordingHub) -> None:
    assert await hub.wait_connected(0.05) is False
    waiter = asyncio.create_task(hub.wait_connected(2))
    await asyncio.sleep(0.01)
    ws, _ = await connect(client)
    assert await waiter is True
    assert await hub.wait_connected(0) is True
    await ws.close()


async def test_config_precedes_command_sent_right_after_wait_connected(
    client: TestClient[Any, Any], hub: RecordingHub
) -> None:
    async def request_when_connected() -> dict[str, Any]:
        assert await hub.wait_connected(2)
        return await hub.request("echo", timeout_s=2)

    task = asyncio.create_task(request_when_connected())
    await asyncio.sleep(0.01)
    ws = await raw_connect(client)
    await ws.send_json(HELLO)
    assert (await next_json(ws))["type"] == "config"
    command = await next_json(ws)
    assert command["type"] == "cmd"
    await ws.send_json({"v": 1, "type": "cmd_result", "id": command["id"], "ok": True})
    assert await task == {}
    await ws.close()


# --- subscriptions ---


async def test_subscription(client: TestClient[Any, Any], hub: RecordingHub) -> None:
    subscription = hub.subscribe()
    await asyncio.wait_for(subscription.wait(), 0.1)
    waiter = asyncio.create_task(subscription.wait())
    await asyncio.sleep(0.02)
    assert not waiter.done()

    ws, _ = await connect(client)
    await asyncio.wait_for(waiter, 1)

    waiter = asyncio.create_task(subscription.wait())
    await asyncio.sleep(0.02)
    assert not waiter.done()
    await ws.close()
    await asyncio.wait_for(waiter, 1)

    for _ in range(3):
        hub.notify()
    await asyncio.wait_for(subscription.wait(), 0.1)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(subscription.wait(), 0.05)

    subscription.close()
    subscription.close()  # a second close does not raise
    hub.notify()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(subscription.wait(), 0.05)


async def test_since_tracks_connection_changes(
    client: TestClient[Any, Any], hub: RecordingHub, clock: FakeClock
) -> None:
    clock.advance(1)
    ws, _ = await connect(client, version="1.2.3")
    connected_at = clock.now()
    assert hub.health().since == connected_at
    clock.advance(7)
    assert hub.health().since == connected_at
    await ws.close()
    await wait_until(lambda: not hub.connected)
    assert hub.health() == ExtensionHealth(connected=False, version="1.2.3", since=clock.now())
