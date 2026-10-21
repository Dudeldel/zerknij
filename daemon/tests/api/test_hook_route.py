"""The shared agent-hook route (`api/hook_route.py`) built with a stub parser.

The Claude route on top of it is covered in `tests/modules/claude/test_routes.py`.
"""

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import aiohttp
import pytest
import structlog
from aiohttp.test_utils import TestClient

from tests.helpers.clock import FakeClock
from zerknij.api.clients import ClientHub
from zerknij.api.hook_route import (
    BAD_EVENT,
    BAD_JSON,
    BAD_SESSION_ID,
    MAX_HOOK_BODY_BYTES,
    NOT_OBJECT,
    TOO_LARGE,
    HookRejected,
    decode_object,
    event_and_session,
    hook_routes,
    short_text,
)
from zerknij.api.server import build_app
from zerknij.catalog import full_catalog
from zerknij.core.actions import ActionRegistry
from zerknij.core.db import Database
from zerknij.core.events import EventBus
from zerknij.core.privacy import PrivacyGate
from zerknij.core.store import StateStore

TOKEN = "s" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PATH = "/hooks/stub"
MARKER = "ZNACZNIK-TRESC-HOOKA"

AiohttpClient = Callable[[aiohttp.web.Application], Awaitable[TestClient[Any, Any]]]


@dataclass(frozen=True)
class StubHook:
    event: str
    session_id: str


def parse_stub(body: bytes) -> StubHook:
    event, session_id = event_and_session(decode_object(body))
    return StubHook(event, session_id)


@pytest.fixture
def hub() -> ClientHub:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    store.register("session")
    return ClientHub(
        store,
        EventBus(clock),
        PrivacyGate(show_counts=True, policy=full_catalog().privacy()),
        ActionRegistry(),
        version="t",
    )


async def make_client(
    aiohttp_client: AiohttpClient, hub: ClientHub, sink: Callable[[StubHook], None]
) -> TestClient[Any, Any]:
    routes = hook_routes(PATH, parse_stub, sink, log_name="stub")
    return await aiohttp_client(build_app(hub, TOKEN, extra_routes=routes))


@pytest.fixture
def received() -> list[StubHook]:
    return []


@pytest.fixture
async def client(
    aiohttp_client: AiohttpClient, hub: ClientHub, received: list[StubHook]
) -> TestClient[Any, Any]:
    return await make_client(aiohttp_client, hub, received.append)


def body_of(event: str = "Stop", session_id: str = "s1", **extra: Any) -> bytes:
    return json.dumps({"hook_event_name": event, "session_id": session_id, **extra}).encode()


async def post(client: TestClient[Any, Any], body: bytes, **kwargs: Any) -> tuple[int, bytes]:
    headers = kwargs.pop("headers", AUTH)
    async with client.post(PATH, data=body, headers=headers, **kwargs) as response:
        return response.status, await response.read()


def error_of(raw: bytes) -> tuple[str, str]:
    body = json.loads(raw)
    assert body["ok"] is False
    return body["error"]["code"], body["error"]["message"]


async def raw_exchange(client: TestClient[Any, Any], *parts: bytes) -> bytes:
    """Sends raw bytes (each part after reading the previous response) and collects the reply."""
    reader, writer = await asyncio.open_connection(client.server.host, client.server.port)
    received = b""
    try:
        for part in parts:
            writer.write(part)
            await writer.drain()
            while True:
                try:
                    chunk = await asyncio.wait_for(reader.read(65536), timeout=0.5)
                except TimeoutError:
                    break
                if not chunk:
                    return received
                received += chunk
    finally:
        writer.close()
        with contextlib.suppress(ConnectionError):
            await writer.wait_closed()
    return received


def raw_head(headers: dict[str, str]) -> bytes:
    lines = [f"POST {PATH} HTTP/1.1", "Host: 127.0.0.1", *(f"{k}: {v}" for k, v in headers.items())]
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


# --- helpers -----------------------------------------------------------------------------------


def test_short_text() -> None:
    assert short_text("abc", 3) == "abc"
    assert short_text("abcd", 3) is None
    assert short_text(5, 3) is None
    assert short_text(None, 3) is None


def test_constant_rejections() -> None:
    assert MAX_HOOK_BODY_BYTES == 4 * 1024 * 1024
    assert BAD_JSON == (400, "bad_message", "Niepoprawny JSON")
    assert NOT_OBJECT == (400, "bad_message", "Oczekiwano obiektu JSON")
    assert BAD_EVENT == (400, "invalid_params", "hook_event_name: wymagany niepusty napis")
    assert BAD_SESSION_ID == (400, "invalid_params", "session_id: wymagany napis 1–128 znaków")
    assert TOO_LARGE == (413, "too_large", "Ciało hooka większe niż 4 MiB")


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b"", BAD_JSON),
        (b"\xff", BAD_JSON),
        pytest.param(b"[" * 100_000, BAD_JSON, id="deeply-nested"),
        (b"[1]", NOT_OBJECT),
    ],
)
def test_decode_object_rejections_carry_no_parser_context(
    body: bytes, expected: tuple[int, str, str]
) -> None:
    with pytest.raises(HookRejected) as caught:
        decode_object(body)
    assert (caught.value.status, caught.value.code, caught.value.message) == expected
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None


def test_decode_object_keeps_every_field() -> None:
    assert decode_object(b'{"a": 1, "b": [2]}') == {"a": 1, "b": [2]}


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"hook_event_name": "Stop", "session_id": "a" * 128}, ("Stop", "a" * 128)),
        ({"hook_event_name": "x" * 64, "session_id": "s"}, ("x" * 64, "s")),
    ],
)
def test_event_and_session_accepts_limits(
    payload: dict[str, Any], expected: tuple[str, str]
) -> None:
    assert event_and_session(payload) == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({}, BAD_EVENT),
        ({"hook_event_name": "", "session_id": "s"}, BAD_EVENT),
        ({"hook_event_name": "x" * 65, "session_id": "s"}, BAD_EVENT),
        ({"hook_event_name": 1, "session_id": "s"}, BAD_EVENT),
        ({"hook_event_name": "Stop"}, BAD_SESSION_ID),
        ({"hook_event_name": "Stop", "session_id": ""}, BAD_SESSION_ID),
        ({"hook_event_name": "Stop", "session_id": "a" * 129}, BAD_SESSION_ID),
        ({"hook_event_name": "Stop", "session_id": "a\nb"}, BAD_SESSION_ID),
        ({"hook_event_name": "Stop", "session_id": 7}, BAD_SESSION_ID),
    ],
)
def test_event_and_session_rejections(
    payload: dict[str, Any], expected: tuple[int, str, str]
) -> None:
    with pytest.raises(HookRejected) as caught:
        event_and_session(payload)
    assert (caught.value.status, caught.value.code, caught.value.message) == expected


# --- token -------------------------------------------------------------------------------------


async def test_token_is_required(client: TestClient[Any, Any], received: list[StubHook]) -> None:
    assert (await post(client, body_of(), headers={}))[0] == 401
    assert (await post(client, body_of(), headers={"Authorization": "Bearer zly"}))[0] == 401
    assert received == []


@pytest.mark.parametrize(
    ("headers", "expected_head"),
    [
        ({"Content-Length": "10"}, b"HTTP/1.1 401"),
        ({"Content-Length": str(MAX_HOOK_BODY_BYTES + 1)}, b"HTTP/1.1 401"),
        (AUTH | {"Content-Length": str(MAX_HOOK_BODY_BYTES + 1)}, b"HTTP/1.1 413"),
    ],
)
async def test_expect_continue_checks_token_and_size(
    client: TestClient[Any, Any],
    received: list[StubHook],
    headers: dict[str, str],
    expected_head: bytes,
) -> None:
    reply = await raw_exchange(client, raw_head(headers | {"Expect": "100-continue"}))
    assert reply.startswith(expected_head)
    assert b"100 Continue" not in reply
    if expected_head == b"HTTP/1.1 413":
        assert error_of(reply.split(b"\r\n\r\n", 1)[1]) == TOO_LARGE[1:]
    assert received == []


async def test_expect_continue_with_token_gets_100_then_204(
    client: TestClient[Any, Any], received: list[StubHook]
) -> None:
    body = body_of()
    headers = AUTH | {"Content-Length": str(len(body)), "Expect": "100-continue"}
    reply = await raw_exchange(client, raw_head(headers), body)
    assert reply.startswith(b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 204")
    assert received == [StubHook("Stop", "s1")]


# --- responses ---------------------------------------------------------------------------------


async def test_valid_hook_is_204_and_reaches_the_sink(
    client: TestClient[Any, Any], received: list[StubHook]
) -> None:
    assert await post(client, body_of("SessionStart", "abc", prompt=MARKER)) == (204, b"")
    assert received == [StubHook("SessionStart", "abc")]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b'{"prompt": "' + MARKER.encode(), BAD_JSON),
        (json.dumps([MARKER]).encode(), NOT_OBJECT),
        (json.dumps({"prompt": MARKER, "session_id": "s"}).encode(), BAD_EVENT),
        (
            json.dumps({"hook_event_name": "Stop", "session_id": MARKER * 10}).encode(),
            BAD_SESSION_ID,
        ),
    ],
)
async def test_rejections_are_400_constants_without_body_text(
    client: TestClient[Any, Any],
    received: list[StubHook],
    body: bytes,
    expected: tuple[int, str, str],
) -> None:
    status, raw = await post(client, body)
    assert (status, *error_of(raw)) == expected
    assert MARKER not in raw.decode()
    assert received == []


async def test_body_over_limit_is_413(
    client: TestClient[Any, Any], received: list[StubHook]
) -> None:
    padding = "x" * MAX_HOOK_BODY_BYTES
    status, raw = await post(client, body_of(padding=padding))
    assert (status, *error_of(raw)) == TOO_LARGE
    assert received == []


async def test_chunked_body_over_limit_is_413(
    client: TestClient[Any, Any], received: list[StubHook]
) -> None:
    body = body_of(padding="x" * MAX_HOOK_BODY_BYTES)

    async def chunks() -> Any:
        for start in range(0, len(body), 256 * 1024):
            yield body[start : start + 256 * 1024]

    status, raw = await post(client, chunks())  # type: ignore[arg-type]
    assert (status, *error_of(raw)) == TOO_LARGE
    assert received == []


async def test_unexpected_parser_exception_is_500_with_class_name_only(
    aiohttp_client: AiohttpClient,
    hub: ClientHub,
    received: list[StubHook],
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A parser bug that quotes the body must not reach aiohttp's own error log."""

    def leaky_parse(body: bytes) -> StubHook:
        raise ValueError(MARKER + body.decode())

    routes = hook_routes(PATH, leaky_parse, received.append, log_name="stub")
    client = await aiohttp_client(build_app(hub, TOKEN, extra_routes=routes))
    caplog.set_level(logging.DEBUG)
    with structlog.testing.capture_logs() as entries:
        status, raw = await post(client, body_of(prompt=MARKER))
    assert (status, *error_of(raw)) == (500, "failed", "Błąd obsługi hooka (ValueError)")
    assert entries == [{"event": "stub_hook_failed", "log_level": "error", "error": "ValueError"}]
    assert received == []
    out, err = capsys.readouterr()
    records = repr([(r.name, r.msg, r.args, r.exc_info, r.exc_text) for r in caplog.records])
    for text in (json.dumps(entries, default=repr), caplog.text, records, out, err, raw.decode()):
        assert MARKER not in text
    assert not [r for r in caplog.records if r.name == "aiohttp.server"]


async def test_sink_exception_is_500_with_class_name_only(
    aiohttp_client: AiohttpClient, hub: ClientHub
) -> None:
    def broken(_hook: StubHook) -> None:
        raise RuntimeError(MARKER)

    client = await make_client(aiohttp_client, hub, broken)
    with structlog.testing.capture_logs() as entries:
        status, raw = await post(client, body_of())
    assert (status, *error_of(raw)) == (500, "failed", "Błąd obsługi hooka (RuntimeError)")
    [failed] = [e for e in entries if e["event"] == "stub_hook_failed"]
    assert failed == {"event": "stub_hook_failed", "log_level": "error", "error": "RuntimeError"}
    assert MARKER not in json.dumps(entries, default=repr)
    assert MARKER not in raw.decode()


# --- logs --------------------------------------------------------------------------------------


async def test_log_events_carry_log_name(client: TestClient[Any, Any]) -> None:
    with structlog.testing.capture_logs() as entries:
        await post(client, body_of("Stop", "s9", prompt=MARKER))
        await post(client, b"{zly")
        await post(client, body_of(padding="x" * MAX_HOOK_BODY_BYTES))
    assert entries == [
        {"event": "stub_hook", "log_level": "debug", "hook_event": "Stop", "session_id": "s9"},
        {
            "event": "stub_hook_rejected",
            "log_level": "info",
            "code": "bad_message",
            "body_bytes": 4,
        },
        {
            "event": "stub_hook_rejected",
            "log_level": "info",
            "code": "too_large",
            "body_bytes": entries[2]["body_bytes"],
        },
    ]
    assert entries[2]["body_bytes"] > MAX_HOOK_BODY_BYTES


async def test_expect_rejection_is_logged_with_log_name(client: TestClient[Any, Any]) -> None:
    declared = MAX_HOOK_BODY_BYTES + 1
    headers = AUTH | {"Content-Length": str(declared), "Expect": "100-continue"}
    with structlog.testing.capture_logs() as entries:
        await raw_exchange(client, raw_head(headers))
    assert entries == [
        {
            "event": "stub_hook_rejected",
            "log_level": "info",
            "code": "too_large",
            "body_bytes": declared,
        }
    ]
