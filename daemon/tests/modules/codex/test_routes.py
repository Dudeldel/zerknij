"""POST /hooks/codex: token, body limit, parser and privacy of hook content.

The generic route behaviour (framing, `Expect`, 500 on a sink error) is covered by
`tests/api/test_hook_route.py`; here the Codex parser and the session state behind the route.
"""

import asyncio
import contextlib
import io
import json
import logging
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

import aiohttp
import pytest
import structlog
from aiohttp.test_utils import TestClient

from tests.helpers.clock import FakeClock
from zerknij.api.clients import ClientHub
from zerknij.api.hook_route import MAX_HOOK_BODY_BYTES, HookRejected
from zerknij.api.server import build_app
from zerknij.catalog import full_catalog
from zerknij.core.actions import ActionRegistry
from zerknij.core.db import Database
from zerknij.core.events import EventBus, EventSubscription
from zerknij.core.privacy import PrivacyGate
from zerknij.core.store import StateStore
from zerknij.core.supervisor import Supervisor
from zerknij.logging_setup import HANDLER_NAME, configure_logging
from zerknij.modules.codex.routes import HOOK_PATH, MAX_CWD_CHARS, codex_hook_routes, parse_hook
from zerknij.modules.codex.sessions import CodexSessionsSource
from zerknij.modules.codex.sessions_logic import CodexHook
from zerknij.modules.codex.store import CodexSessionStore
from zerknij.sources.session_logic import SessionData, SessionStateName

TOKEN = "k" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
TOPIC = "codex_sessions"
MiB = 1024 * 1024

AiohttpClient = Callable[[aiohttp.web.Application], Awaitable[TestClient[Any, Any]]]


@dataclass
class Rig:
    clock: FakeClock
    db_path: Path
    db: Database
    store: StateStore
    events: EventBus
    source: CodexSessionsSource
    hub: ClientHub

    def session(self, state: SessionStateName) -> None:
        self.store.publish("session", SessionData(state=state, since=self.clock.now()))

    def sessions(self) -> list[dict[str, Any]]:
        """Sessions in the topic; before the first publication: an empty list."""
        state = self.store.get(TOPIC)
        assert state is not None
        return [] if state.data is None else state.data["sessions"]


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    clock = FakeClock()
    db_path = tmp_path / "state.db"
    db = Database(db_path)
    store = StateStore(db, clock)
    store.register("session")
    events = EventBus(clock)
    supervisor = Supervisor(store, events, clock)
    table = CodexSessionStore(db.connection)
    table.create()
    source = CodexSessionsSource(store, events, table, clock, max_items=20)
    supervisor.add(source)
    hub = ClientHub(
        store,
        events,
        PrivacyGate(show_counts=True, policy=full_catalog().privacy()),
        ActionRegistry(),
        version="t",
    )
    yield Rig(clock, db_path, db, store, events, source, hub)
    db.close()


@pytest.fixture
async def client(aiohttp_client: AiohttpClient, rig: Rig) -> TestClient[Any, Any]:
    routes = codex_hook_routes(rig.source.handle_hook)
    return await aiohttp_client(build_app(rig.hub, TOKEN, extra_routes=routes))


def hook_body(event: str, session_id: str = "s1", **extra: Any) -> dict[str, Any]:
    """A body shaped like Codex's hook stdin (keys seen in D0's L4)."""
    return {
        "session_id": session_id,
        "turn_id": "t1",
        "transcript_path": f"/home/u/.codex/sessions/{session_id}.jsonl",
        "cwd": "/w/repo",
        "model": "gpt-5-codex",
        "permission_mode": "default",
        "hook_event_name": event,
        **extra,
    }


async def post(
    client: TestClient[Any, Any], body: bytes | dict[str, Any], **kwargs: Any
) -> tuple[int, bytes]:
    data = json.dumps(body).encode() if isinstance(body, dict) else body
    headers = kwargs.pop("headers", AUTH)
    async with client.post(HOOK_PATH, data=data, headers=headers, **kwargs) as response:
        return response.status, await response.read()


def drain(subscription: EventSubscription) -> list[Any]:
    queue = subscription._queue
    out = []
    while not queue.empty():
        out.append(queue.get_nowait())
    return out


def error_of(raw: bytes) -> tuple[str, str]:
    """`(code, message)` of an error response."""
    body = json.loads(raw)
    assert body["ok"] is False
    return body["error"]["code"], body["error"]["message"]


# --- parse_hook -------------------------------------------------------------------------------


def test_hook_path() -> None:
    assert HOOK_PATH == "/hooks/codex"
    assert MAX_CWD_CHARS == 4096


def test_parse_hook_result_has_exactly_three_fields() -> None:
    hook = parse_hook(json.dumps(hook_body("PermissionRequest", tool_name="Bash")).encode())
    assert [f.name for f in fields(hook)] == ["event", "session_id", "cwd"]
    assert hook == CodexHook("PermissionRequest", "s1", cwd="/w/repo")


@pytest.mark.parametrize("cwd", [5, None, "/" + "a" * 4096, ["/w"], {"p": "/w"}])
def test_bad_cwd_is_absent(cwd: Any) -> None:
    assert parse_hook(json.dumps(hook_body("Stop", cwd=cwd)).encode()).cwd is None


def test_missing_cwd_is_absent() -> None:
    body = hook_body("Stop")
    del body["cwd"]
    assert parse_hook(json.dumps(body).encode()).cwd is None


def test_cwd_4096_chars_is_kept() -> None:
    cwd = "/" + "a" * 4095
    assert parse_hook(json.dumps(hook_body("Stop", cwd=cwd)).encode()).cwd == cwd


def test_rejection_does_not_chain_the_parser_exception() -> None:
    with pytest.raises(HookRejected) as caught:
        parse_hook(b'{"prompt": "tajne')
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


# --- token -------------------------------------------------------------------------------------


async def test_missing_or_wrong_token_is_401(client: TestClient[Any, Any], rig: Rig) -> None:
    body = hook_body("UserPromptSubmit", prompt="p")
    assert (await post(client, body, headers={}))[0] == 401
    assert (await post(client, body, headers={"Authorization": "Bearer zly"}))[0] == 401
    assert (await post(client, body, headers={}, params={"token": "zly"}))[0] == 401
    assert rig.sessions() == []


async def test_query_token_is_accepted(client: TestClient[Any, Any], rig: Rig) -> None:
    status, raw = await post(client, hook_body("SessionStart"), headers={}, params={"token": TOKEN})
    assert (status, raw) == (204, b"")
    assert [s["state"] for s in rig.sessions()] == ["idle"]


async def raw_exchange(client: TestClient[Any, Any], *parts: bytes) -> bytes:
    """Sends raw bytes (each part after reading the previous response) and collects the response."""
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


def raw_head(path: str, headers: dict[str, str]) -> bytes:
    lines = [f"POST {path} HTTP/1.1", "Host: 127.0.0.1", *(f"{k}: {v}" for k, v in headers.items())]
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


@pytest.mark.parametrize(
    ("headers", "expected_head"),
    [
        ({"Content-Length": "10"}, b"HTTP/1.1 401"),
        ({"Authorization": "Bearer zly", "Content-Length": "10"}, b"HTTP/1.1 401"),
        (AUTH | {"Content-Length": str(MAX_HOOK_BODY_BYTES + 1)}, b"HTTP/1.1 413"),
    ],
)
async def test_expect_continue_is_refused_before_the_body(
    client: TestClient[Any, Any], rig: Rig, headers: dict[str, str], expected_head: bytes
) -> None:
    received = await raw_exchange(client, raw_head(HOOK_PATH, headers | {"Expect": "100-continue"}))
    assert received.startswith(expected_head)
    assert b"100 Continue" not in received
    assert rig.sessions() == []


async def test_expect_continue_with_valid_token_gets_100_then_204(
    client: TestClient[Any, Any], rig: Rig
) -> None:
    body = json.dumps(hook_body("UserPromptSubmit", prompt="p")).encode()
    headers = AUTH | {"Content-Length": str(len(body)), "Expect": "100-continue"}
    received = await raw_exchange(client, raw_head(HOOK_PATH, headers), body)
    assert received.startswith(b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 204")
    assert [s["state"] for s in rig.sessions()] == ["working"]


# --- session cycle and rejections --------------------------------------------------------------


async def test_session_cycle_with_both_events(client: TestClient[Any, Any], rig: Rig) -> None:
    subscription = rig.events.subscribe()
    for event in ("SessionStart", "UserPromptSubmit", "PermissionRequest", "PostToolUse", "Stop"):
        assert await post(client, hook_body(event)) == (204, b"")
    [session] = rig.sessions()
    assert (session["id"], session["project"], session["state"]) == ("s1", "repo", "done")
    assert [(e.kind, e.data) for e in drain(subscription)] == [
        ("codex.needs_input", {"session_id": "s1", "project": "repo"}),
        ("codex.finished", {"session_id": "s1", "project": "repo"}),
    ]


async def test_hook_is_accepted_while_locked(client: TestClient[Any, Any], rig: Rig) -> None:
    rig.session(SessionStateName.LOCKED)
    assert (await post(client, hook_body("UserPromptSubmit", prompt="p")))[0] == 204
    assert [s["state"] for s in rig.sessions()] == ["working"]


async def test_ignored_event_is_accepted_and_changes_nothing(
    client: TestClient[Any, Any], rig: Rig
) -> None:
    assert await post(client, hook_body("SubagentStart")) == (204, b"")
    assert rig.sessions() == []


BAD_JSON = (400, "bad_message", "Niepoprawny JSON")
NOT_OBJECT = (400, "bad_message", "Oczekiwano obiektu JSON")
NO_EVENT = (400, "invalid_params", "hook_event_name: wymagany niepusty napis")
NO_SESSION = (400, "invalid_params", "session_id: wymagany napis 1–128 znaków")


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b"", BAD_JSON),
        (b'{"prompt": "SEKRET', BAD_JSON),
        (b"\xff\xfe", BAD_JSON),
        (b'["SEKRET"]', NOT_OBJECT),
        (b'{"session_id": "s1", "prompt": "SEKRET"}', NO_EVENT),
        (b'{"session_id": "s1", "hook_event_name": 5}', NO_EVENT),
        (b'{"hook_event_name": "Stop", "last_assistant_message": "SEKRET"}', NO_SESSION),
        (b'{"hook_event_name": "Stop", "session_id": "a\\nb"}', NO_SESSION),
        (json.dumps({"hook_event_name": "Stop", "session_id": "a" * 129}).encode(), NO_SESSION),
    ],
)
async def test_rejections_leave_the_state_unchanged(
    client: TestClient[Any, Any], rig: Rig, body: bytes, expected: tuple[int, str, str]
) -> None:
    assert (await post(client, hook_body("UserPromptSubmit")))[0] == 204
    before = rig.store.get(TOPIC)
    subscription = rig.events.subscribe()
    status, raw = await post(client, body)
    assert (status, *error_of(raw)) == expected
    assert b"SEKRET" not in raw
    assert rig.store.get(TOPIC) == before
    assert drain(subscription) == []


async def test_body_over_limit_is_413(client: TestClient[Any, Any], rig: Rig) -> None:
    head = json.dumps(hook_body("UserPromptSubmit", prompt="")).encode()[:-2]
    body = head + b"x" * (MAX_HOOK_BODY_BYTES + 1 - len(head)) + b'"}'
    status, raw = await post(client, body)
    assert (status, *error_of(raw)) == (413, "too_large", "Ciało hooka większe niż 4 MiB")
    assert rig.sessions() == []


# --- hook content is never kept ----------------------------------------------------------------


@pytest.fixture
def real_logging() -> Iterator[io.StringIO]:
    """Production log config at DEBUG; returns the buffer with the daemon handler's JSON lines."""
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


def content_fields(marker: str) -> dict[str, Any]:
    """Every content-bearing field of Codex hook bodies, and unknown ones, with a marker."""
    return {
        "prompt": marker,
        "last_assistant_message": marker,
        "transcript_path": f"/home/u/.codex/sessions/{marker}.jsonl",
        "model": marker,
        "turn_id": marker,
        "permission_mode": marker,
        "tool_name": marker,
        "tool_input": {"command": marker},
        "tool_response": {"stdout": marker},
        "tool_use_id": marker,
        "source": marker,
        "stop_hook_active": False,
        "nieznane_pole": marker,
        marker: [marker],
    }


# Accepted behaviour of the shared route (token-guarded, debug level, as for Claude): the debug
# `codex_hook` line carries the body's event name (`hook_event`) and `session_id`. Nothing else
# from the body may appear anywhere, which the markers below check.
async def send_everything(client: TestClient[Any, Any], marker: str) -> list[tuple[int, bytes]]:
    over_limit = json.dumps(
        hook_body("UserPromptSubmit", **content_fields(marker))
        | {"padding": (marker + " ") * (4 * MiB // (len(marker) + 1) + 1)}
    ).encode()
    assert len(over_limit) > MAX_HOOK_BODY_BYTES
    results = [
        await post(client, hook_body(event, **content_fields(marker)))
        for event in (
            "SessionStart",
            "UserPromptSubmit",
            "PostToolUse",
            "PermissionRequest",
            "Stop",
            "PreToolUse",
        )
    ]
    results += [
        await post(client, hook_body("Interrupt", "s2", **content_fields(marker))),
        await post(client, hook_body("SessionEnd", "s3", **content_fields(marker))),
        await post(client, b'{"prompt": "' + marker.encode() + b'", "session_id": '),
        await post(client, {"hook_event_name": "Stop", **content_fields(marker)}),
        await post(client, hook_body(marker * 3, **content_fields(marker))),
        await post(client, over_limit),
        await post(
            client,
            hook_body("UserPromptSubmit", "s-zly-token", **content_fields(marker)),
            headers={"Authorization": "Bearer zly"},
        ),
    ]
    assert [status for status, _ in results] == [204] * 8 + [400, 400, 400, 413, 401]
    return results


@pytest.mark.parametrize("logs", ["structlog", "stdlib"])
async def test_hook_content_never_stored_logged_or_published(
    client: TestClient[Any, Any],
    rig: Rig,
    logs: str,
    request: pytest.FixtureRequest,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    marker = f"ZNACZNIK-{uuid.uuid4().hex}"
    subscription = rig.events.subscribe()
    captured: list[dict[str, Any]] = []
    journal = io.StringIO()
    if logs == "stdlib":
        journal = request.getfixturevalue("real_logging")
        caplog.set_level(logging.DEBUG)
        results = await send_everything(client, marker)
    else:
        with structlog.testing.capture_logs() as captured:
            results = await send_everything(client, marker)
        assert {e["event"] for e in captured} >= {"codex_hook", "codex_hook_rejected"}

    assert sorted((s["id"], s["state"]) for s in rig.sessions()) == [
        ("s1", "done"),
        ("s2", "idle"),
    ]
    snapshot = {name: s.model_dump(mode="json") for name, s in rig.store.snapshot().items()}
    events = [e.model_dump(mode="json") for e in drain(subscription)]
    assert [e["kind"] for e in events] == ["codex.needs_input", "codex.finished"]
    out, err = capsys.readouterr()
    texts = {
        "snapshot": json.dumps(snapshot),
        "events": json.dumps(events),
        "structlog": json.dumps(captured, default=repr),
        "caplog": caplog.text + repr([(r.msg, r.args) for r in caplog.records]),
        "journal": journal.getvalue(),
        "stdout": out,
        "stderr": err,
        "responses": repr([raw for _, raw in results]),
    }
    if logs == "stdlib":
        assert '"event": "codex_hook"' in journal.getvalue()  # the logs really went to the handler
    for where, text in texts.items():
        assert marker not in text, where

    for path in (rig.db_path, rig.db_path.with_name("state.db-wal")):
        if path.exists():
            assert marker.encode() not in path.read_bytes(), path.name
    rig.db.close()
    rig.db = Database(rig.db_path)  # the fixture closes the fresh connection
    assert marker.encode() not in rig.db_path.read_bytes()
