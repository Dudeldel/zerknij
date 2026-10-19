"""POST /hooks/claude (spec §7.12, §12): token, body limit, parser and privacy of hook content."""

import asyncio
import contextlib
import io
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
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
from zerknij.modules.claude.routes import HOOK_PATH, claude_hook_routes, parse_hook
from zerknij.modules.claude.sessions import ClaudeSessionsSource
from zerknij.modules.claude.sessions_logic import FINISHED, ClaudeHook
from zerknij.modules.claude.store import ClaudeSessionStore
from zerknij.sources.session_logic import SessionData, SessionStateName

TOKEN = "h" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
TOPIC = "claude_sessions"
MiB = 1024 * 1024

AiohttpClient = Callable[[aiohttp.web.Application], Awaitable[TestClient[Any, Any]]]


@dataclass
class Rig:
    clock: FakeClock
    db_path: Path
    db: Database
    store: StateStore
    events: EventBus
    source: ClaudeSessionsSource
    hub: ClientHub

    def session(self, state: SessionStateName) -> None:
        self.store.publish("session", SessionData(state=state, since=self.clock.now()))

    def sessions(self) -> list[dict[str, Any]]:
        """Sessions in the topic; before the first publication (source not started): empty list."""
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
    table = ClaudeSessionStore(db.connection)
    table.create()
    source = ClaudeSessionsSource(store, events, table, clock, max_items=20)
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


async def make_client(
    aiohttp_client: AiohttpClient, rig: Rig, sink: Callable[[ClaudeHook], None] | None = None
) -> TestClient[Any, Any]:
    routes = claude_hook_routes(sink or rig.source.handle_hook)
    return await aiohttp_client(build_app(rig.hub, TOKEN, extra_routes=routes))


@pytest.fixture
async def client(aiohttp_client: AiohttpClient, rig: Rig) -> TestClient[Any, Any]:
    return await make_client(aiohttp_client, rig)


def hook_body(event: str, session_id: str = "s1", **extra: Any) -> dict[str, Any]:
    """Body shaped like the Claude Code hook stdin (fields shared with the hooks documentation)."""
    return {
        "session_id": session_id,
        "transcript_path": f"/home/u/.claude/projects/x/{session_id}.jsonl",
        "cwd": "/w/repo",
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


def error_of(raw: bytes) -> dict[str, Any]:
    body = json.loads(raw)
    assert body["ok"] is False
    error: dict[str, Any] = body["error"]
    return error


# --- token and method --------------------------------------------------------------------------


async def test_missing_or_wrong_token_is_401(client: TestClient[Any, Any], rig: Rig) -> None:
    body = hook_body("UserPromptSubmit", prompt="p")
    assert (await post(client, body, headers={}))[0] == 401
    assert (await post(client, body, headers={"Authorization": "Bearer zly"}))[0] == 401
    assert (await post(client, body, headers={}, params={"token": "zly"}))[0] == 401
    assert rig.sessions() == []


async def test_bearer_header_and_query_token_are_accepted(client: TestClient[Any, Any]) -> None:
    assert await post(client, hook_body("SessionStart", "a", source="startup")) == (204, b"")
    status, raw = await post(
        client,
        hook_body("SessionStart", "b", source="startup"),
        headers={},
        params={"token": TOKEN},
    )
    assert (status, raw) == (204, b"")


async def test_get_is_405(client: TestClient[Any, Any]) -> None:
    async with client.get(HOOK_PATH, headers=AUTH) as response:
        assert response.status == 405


async def test_build_app_without_extra_routes_has_no_hook_route(
    aiohttp_client: AiohttpClient, rig: Rig
) -> None:
    plain = await aiohttp_client(build_app(rig.hub, TOKEN))
    assert (await post(plain, hook_body("Stop")))[0] == 404


# --- session cycle -----------------------------------------------------------------------------


async def test_session_cycle_ends_done_with_one_finished_event(
    client: TestClient[Any, Any], rig: Rig
) -> None:
    subscription = rig.events.subscribe()
    assert (await post(client, hook_body("SessionStart", source="startup")))[0] == 204
    assert (await post(client, hook_body("UserPromptSubmit", prompt="napisz test")))[0] == 204
    assert (await post(client, hook_body("Stop", stop_hook_active=False)))[0] == 204
    [session] = rig.sessions()
    assert session["id"] == "s1"
    assert session["state"] == "done"
    assert session["project"] == "repo"
    events = drain(subscription)
    assert [(e.kind, e.data) for e in events] == [
        (FINISHED, {"session_id": "s1", "project": "repo"})
    ]


async def test_hook_is_accepted_while_locked_and_changes_state(
    client: TestClient[Any, Any], rig: Rig
) -> None:
    rig.session(SessionStateName.LOCKED)
    assert (await post(client, hook_body("UserPromptSubmit", prompt="p")))[0] == 204
    assert [s["state"] for s in rig.sessions()] == ["working"]
    assert (await post(client, hook_body("Stop")))[0] == 204
    assert [s["state"] for s in rig.sessions()] == ["done"]


async def test_unknown_event_name_is_accepted(client: TestClient[Any, Any], rig: Rig) -> None:
    assert await post(client, hook_body("PreCompact")) == (204, b"")
    assert rig.sessions() == []


# --- parse_hook -------------------------------------------------------------------------------


def test_parse_hook_result_has_exactly_five_fields() -> None:
    hook = parse_hook(json.dumps(hook_body("SessionStart", source="compact")).encode())
    assert [f.name for f in fields(hook)] == [
        "event",
        "session_id",
        "cwd",
        "source",
        "notification_type",
    ]
    assert hook == ClaudeHook("SessionStart", "s1", cwd="/w/repo", source="compact")


def test_source_only_for_session_start() -> None:
    hook = parse_hook(json.dumps(hook_body("Stop", source="startup")).encode())
    assert hook.source is None


@pytest.mark.parametrize("source", [5, "x" * 33, None, ["compact"]])
def test_bad_source_is_absent(source: Any) -> None:
    assert parse_hook(json.dumps(hook_body("SessionStart", source=source)).encode()).source is None


def test_notification_type_is_taken_from_notification() -> None:
    body = hook_body(
        "Notification",
        message="Claude needs your permission",
        title="Permission needed",
        notification_type="permission_prompt",
    )
    assert parse_hook(json.dumps(body).encode()).notification_type == "permission_prompt"


@pytest.mark.parametrize(
    ("event", "value"),
    [("Stop", "permission_prompt"), ("Notification", 5), ("Notification", "x" * 65)],
)
def test_notification_type_otherwise_absent(event: str, value: Any) -> None:
    body = hook_body(event, notification_type=value)
    assert parse_hook(json.dumps(body).encode()).notification_type is None


def test_notification_type_64_chars_is_kept() -> None:
    body = hook_body("Notification", notification_type="x" * 64)
    assert parse_hook(json.dumps(body).encode()).notification_type == "x" * 64


@pytest.mark.parametrize("cwd", [5, None, "/" + "a" * 4096, ["/w"]])
def test_bad_cwd_is_absent(cwd: Any) -> None:
    assert parse_hook(json.dumps(hook_body("Stop", cwd=cwd)).encode()).cwd is None


def test_cwd_4096_chars_is_kept() -> None:
    cwd = "/" + "a" * 4095
    assert parse_hook(json.dumps(hook_body("Stop", cwd=cwd)).encode()).cwd == cwd


def test_non_utf8_body_is_bad_json() -> None:
    with pytest.raises(HookRejected) as caught:
        parse_hook(json.dumps(hook_body("Stop")).encode("utf-16"))
    assert (caught.value.status, caught.value.code) == (400, "bad_message")


def test_deep_nesting_is_bad_json() -> None:
    with pytest.raises(HookRejected) as caught:
        parse_hook(b"[" * 100_000 + b"]" * 100_000)
    assert caught.value.message == "Niepoprawny JSON"


def test_rejection_does_not_chain_the_parser_exception() -> None:
    """JSONDecodeError carries the whole body (`doc`), so it must not hang on HookRejected."""
    with pytest.raises(HookRejected) as caught:
        parse_hook(b'{"prompt": "tajne')
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


BAD_JSON = (400, "bad_message", "Niepoprawny JSON")
NOT_OBJECT = (400, "bad_message", "Oczekiwano obiektu JSON")
NO_EVENT = (400, "invalid_params", "hook_event_name: wymagany niepusty napis")
NO_SESSION = (400, "invalid_params", "session_id: wymagany napis 1–128 znaków")


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b"", BAD_JSON),
        (b"{", BAD_JSON),
        (b"\xff\xfe", BAD_JSON),
        (b"[]", NOT_OBJECT),
        (b'"x"', NOT_OBJECT),
        (b"{}", NO_EVENT),
        (b'{"session_id": "s1"}', NO_EVENT),
        (b'{"session_id": "s1", "hook_event_name": ""}', NO_EVENT),
        (b'{"session_id": "s1", "hook_event_name": 5}', NO_EVENT),
        (json.dumps({"session_id": "s1", "hook_event_name": "x" * 65}).encode(), NO_EVENT),
        (b'{"hook_event_name": "Stop"}', NO_SESSION),
        (b'{"hook_event_name": "Stop", "session_id": ""}', NO_SESSION),
        (json.dumps({"hook_event_name": "Stop", "session_id": "a" * 129}).encode(), NO_SESSION),
        (b'{"hook_event_name": "Stop", "session_id": "a\\nb"}', NO_SESSION),
        (b'{"hook_event_name": "Stop", "session_id": 123}', NO_SESSION),
    ],
)
async def test_rejections(
    client: TestClient[Any, Any], rig: Rig, body: bytes, expected: tuple[int, str, str]
) -> None:
    with pytest.raises(HookRejected) as caught:
        parse_hook(body)
    assert (caught.value.status, caught.value.code, caught.value.message) == expected
    status, raw = await post(client, body)
    error = error_of(raw)
    assert (status, error["code"], error["message"]) == expected
    assert rig.sessions() == []


async def test_session_id_limits_are_inclusive(client: TestClient[Any, Any], rig: Rig) -> None:
    assert (await post(client, hook_body("UserPromptSubmit", "a" * 128)))[0] == 204
    assert (await post(client, hook_body("UserPromptSubmit", "b")))[0] == 204
    assert sorted(s["id"] for s in rig.sessions()) == ["a" * 128, "b"]


async def test_numeric_cwd_is_accepted_as_missing(client: TestClient[Any, Any], rig: Rig) -> None:
    assert (await post(client, hook_body("UserPromptSubmit", cwd=5)))[0] == 204
    [session] = rig.sessions()
    assert session["cwd"] == ""
    assert session["project"] == ""


# --- body limit --------------------------------------------------------------------------------

TOO_LARGE = (413, "too_large", "Ciało hooka większe niż 4 MiB")


def padded_hook(total: int) -> bytes:
    """A valid `UserPromptSubmit` hook of exactly `total` bytes."""
    head = json.dumps(hook_body("UserPromptSubmit", prompt="")).encode()[:-2]  # without `"}`
    return head + b"x" * (total - len(head) - 2) + b'"}'


async def test_body_over_limit_with_content_length_is_413(
    client: TestClient[Any, Any], rig: Rig
) -> None:
    body = padded_hook(MAX_HOOK_BODY_BYTES + 1)
    status, raw = await post(client, body)
    error = error_of(raw)
    assert (status, error["code"], error["message"]) == TOO_LARGE
    assert rig.sessions() == []


async def test_chunked_body_over_limit_is_413(client: TestClient[Any, Any], rig: Rig) -> None:
    """Without `Content-Length` the limit counts bytes while reading."""
    body = padded_hook(MAX_HOOK_BODY_BYTES + 1)

    async def chunks() -> AsyncIterator[bytes]:
        for start in range(0, len(body), 256 * 1024):
            yield body[start : start + 256 * 1024]

    status, raw = await post(client, chunks())  # type: ignore[arg-type]
    error = error_of(raw)
    assert (status, error["code"], error["message"]) == TOO_LARGE
    assert rig.sessions() == []


async def test_body_just_below_limit_is_accepted(client: TestClient[Any, Any], rig: Rig) -> None:
    body = padded_hook(MAX_HOOK_BODY_BYTES)
    assert len(body) == MAX_HOOK_BODY_BYTES
    assert (await post(client, body))[0] == 204
    assert [s["state"] for s in rig.sessions()] == ["working"]


async def test_other_routes_keep_the_default_1_mib_limit(
    client: TestClient[Any, Any], rig: Rig
) -> None:
    rig.session(SessionStateName.ACTIVE)  # outside `active` the action does not read the body
    body = b'{"x": "' + b"a" * (MiB + 1) + b'"}'
    async with client.post("/api/v1/actions/echo", data=body, headers=AUTH) as response:
        assert response.status == 413


# --- sink error --------------------------------------------------------------------------------


async def test_sink_exception_is_500_with_class_name_only(
    aiohttp_client: AiohttpClient,
    rig: Rig,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def broken(_hook: ClaudeHook) -> None:
        raise RuntimeError("TAJNE")

    client = await make_client(aiohttp_client, rig, broken)
    caplog.set_level(logging.DEBUG)
    with structlog.testing.capture_logs() as entries:
        status, raw = await post(client, hook_body("Stop"))
    error = error_of(raw)
    assert (status, error["code"], error["message"]) == (
        500,
        "failed",
        "Błąd obsługi hooka (RuntimeError)",
    )
    [failed] = [e for e in entries if e["event"] == "claude_hook_failed"]
    assert failed["error"] == "RuntimeError"
    out, err = capsys.readouterr()
    for text in (json.dumps(entries, default=repr), caplog.text, out, err, raw.decode()):
        assert "TAJNE" not in text


# --- logs --------------------------------------------------------------------------------------


async def test_log_events_and_fields(client: TestClient[Any, Any]) -> None:
    """`event` is the entry name in structlog, so the hook name goes in the `hook_event` field."""
    with structlog.testing.capture_logs() as entries:
        await post(client, hook_body("Stop", "s9"))
        await post(client, b"{zly")
    [hook] = [e for e in entries if e["event"] == "claude_hook"]
    assert hook == {
        "event": "claude_hook",
        "log_level": "debug",
        "hook_event": "Stop",
        "session_id": "s9",
    }
    [rejected] = [e for e in entries if e["event"] == "claude_hook_rejected"]
    assert rejected == {
        "event": "claude_hook_rejected",
        "log_level": "info",
        "code": "bad_message",
        "body_bytes": 4,
    }


# --- Review Focus 1: hook content is never kept ------------------------------------------------


@pytest.fixture
def real_logging() -> Iterator[io.StringIO]:
    """Production log config at DEBUG; returns the buffer with the daemon handler's JSON lines.

    Handler gets its own buffer, because pytest swaps `sys.stdout` between test phases.
    """
    root = logging.getLogger()
    root_level = root.level
    quiet = {name: logging.getLogger(name).level for name in ("httpx", "httpcore", "aiohttp")}
    configure_logging("DEBUG")
    # Without the logger cache: otherwise modules would keep this configuration after the test.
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
    """Content-bearing fields the daemon must reject, and an unknown field with a marker."""
    return {
        "prompt": marker,
        "message": marker,
        "title": marker,
        "tool_name": "Bash",
        "tool_input": {"command": marker},
        "tool_response": {"stdout": marker},
        "transcript_path": f"/home/u/.claude/projects/{marker}.jsonl",
        "nieznane_pole": marker,
        marker: [marker],
    }


async def send_everything(client: TestClient[Any, Any], marker: str) -> list[tuple[int, bytes]]:
    """Each request once; bodies of about 1 and 4 MiB individually."""
    big = (marker + " ") * (MiB // (len(marker) + 1))
    over_limit = json.dumps(
        hook_body("UserPromptSubmit", **content_fields(marker))
        | {"padding": (marker + " ") * (4 * MiB // (len(marker) + 1) + 1)}
    ).encode()
    assert len(over_limit) > MAX_HOOK_BODY_BYTES

    async def chunked() -> AsyncIterator[bytes]:
        # Without `Content-Length`: reading is aborted midway, once the limit is exceeded.
        for start in range(0, len(over_limit), 256 * 1024):
            yield over_limit[start : start + 256 * 1024]

    results = [
        await post(client, hook_body("UserPromptSubmit", **content_fields(marker))),
        await post(
            client,
            hook_body(
                "Notification", notification_type="permission_prompt", **content_fields(marker)
            ),
        ),
        await post(
            client,
            hook_body("PostToolUse", **(content_fields(marker) | {"tool_response": big})),
        ),
        await post(client, b'{"prompt": "' + marker.encode() + b'", "session_id": '),
        await post(
            client,
            {"hook_event_name": "UserPromptSubmit", **content_fields(marker)},
        ),
        await post(client, over_limit),
        await post(client, chunked()),  # type: ignore[arg-type]
        await post(
            client,
            hook_body("UserPromptSubmit", "s-zly-token", **content_fields(marker)),
            headers={"Authorization": "Bearer zly"},
        ),
    ]
    assert [status for status, _ in results] == [204, 204, 204, 400, 400, 413, 413, 401]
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
        assert {e["event"] for e in captured} >= {"claude_hook", "claude_hook_rejected"}

    # State: the session from hooks is there, the content is not.
    assert [s["state"] for s in rig.sessions()] == ["working"]
    snapshot = {name: s.model_dump(mode="json") for name, s in rig.store.snapshot().items()}
    events = [e.model_dump(mode="json") for e in drain(subscription)]
    assert [e["kind"] for e in events] == ["claude.needs_input"]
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
        assert '"event": "claude_hook"' in journal.getvalue()  # the logs really went to the handler
    for where, text in texts.items():
        assert marker not in text, where

    files = [rig.db_path, rig.db_path.with_name("state.db-wal")]
    assert files[1].exists()
    for path in files:
        assert marker.encode() not in path.read_bytes(), path.name
    rig.db.close()
    rig.db = Database(rig.db_path)  # the fixture will close the fresh connection
    assert marker.encode() not in rig.db_path.read_bytes()


# --- HTTP framing and Expect (raw socket) ------------------------------------------------------


async def raw_exchange(client: TestClient[Any, Any], *parts: bytes) -> bytes:
    """Sends raw bytes (each part after reading the previous response) and collects the response.

    The server closes the connection after a framing error; otherwise a 2 s silence limit ends it.
    """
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


def marked_body(marker: str) -> bytes:
    return json.dumps(hook_body("UserPromptSubmit", **content_fields(marker))).encode()


def assert_no_marker_in_logs(
    marker: str,
    journal: io.StringIO,
    entries: list[dict[str, Any]],
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> str:
    """Checks all log outputs; returns the daemon handler's JSON lines."""
    out, err = capsys.readouterr()
    texts = {
        "journal": journal.getvalue(),
        "structlog": json.dumps(entries, default=repr),
        "caplog": caplog.text,
        "records": repr([(r.msg, r.args, r.exc_info, r.exc_text) for r in caplog.records]),
        "stdout": out,
        "stderr": err,
    }
    for where, text in texts.items():
        assert marker not in text, where
    return journal.getvalue()


async def test_bad_chunk_framing_does_not_log_the_body(
    client: TestClient[Any, Any],
    real_logging: io.StringIO,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The aiohttp parser quotes bytes around the error in the exception (aiohttp.server, ERROR)."""
    marker = f"ZNACZNIK-{uuid.uuid4().hex}"
    body = marked_body(marker)
    caplog.set_level(logging.INFO)
    head = raw_head(HOOK_PATH, AUTH | {"Transfer-Encoding": "chunked"})
    with structlog.testing.capture_logs() as entries:
        await raw_exchange(client, head + b"5\r\n" + body + b"\r\n0\r\n\r\n")
    out = assert_no_marker_in_logs(marker, real_logging, entries, caplog, capsys)
    assert any(r.name == "aiohttp.server" and r.levelno >= logging.ERROR for r in caplog.records)
    assert "Error handling request" in out


@pytest.mark.parametrize("keep_alive_first", [False, True])
async def test_short_content_length_does_not_log_the_rest_of_the_body(
    client: TestClient[Any, Any],
    real_logging: io.StringIO,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    keep_alive_first: bool,
) -> None:
    """The rest of the body past `Content-Length` is a new request with a bad line for aiohttp.

    On the first request of a connection aiohttp logs it at DEBUG, on later ones at ERROR.
    """
    marker = f"ZNACZNIK-{uuid.uuid4().hex}"
    body = marked_body(marker)
    caplog.set_level(logging.DEBUG)
    parts = []
    if keep_alive_first:
        valid = json.dumps(hook_body("SessionStart", "k1", source="startup")).encode()
        parts.append(raw_head(HOOK_PATH, AUTH | {"Content-Length": str(len(valid))}) + valid)
    parts.append(raw_head(HOOK_PATH, AUTH | {"Content-Length": "5"}) + body)
    with structlog.testing.capture_logs() as entries:
        received = await raw_exchange(client, *parts)
    if keep_alive_first:
        assert received.startswith(b"HTTP/1.1 204")
    out = assert_no_marker_in_logs(marker, real_logging, entries, caplog, capsys)
    level = logging.ERROR if keep_alive_first else logging.DEBUG
    assert any(r.name == "aiohttp.server" and r.levelno == level for r in caplog.records)
    assert "Error handling request" in out


@pytest.mark.usefixtures("real_logging")
async def test_sanitized_record_keeps_class_name_and_status(
    client: TestClient[Any, Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    head = raw_head(HOOK_PATH, AUTH | {"Transfer-Encoding": "chunked"})
    await raw_exchange(client, head + b"5\r\n" + marked_body("x") + b"\r\n0\r\n\r\n")
    [record] = [r for r in caplog.records if r.name == "aiohttp.server"]
    assert record.exc_info is None
    assert record.args == ()
    message = record.getMessage()
    assert message.startswith("Error handling request from ")
    assert "400" in message
    assert re.search(r" \(Bad\w+( <- \w+)*, 400\)$", message)  # exception classes and code


@pytest.mark.parametrize(
    ("headers", "expected_head"),
    [
        ({"Content-Length": "10"}, b"HTTP/1.1 401"),
        ({"Authorization": "Bearer zly", "Content-Length": "10"}, b"HTTP/1.1 401"),
        (AUTH | {"Content-Length": str(MAX_HOOK_BODY_BYTES + 1)}, b"HTTP/1.1 413"),
        ({"Content-Length": str(MAX_HOOK_BODY_BYTES + 1)}, b"HTTP/1.1 401"),
    ],
)
async def test_expect_continue_is_refused_before_the_body(
    client: TestClient[Any, Any], rig: Rig, headers: dict[str, str], expected_head: bytes
) -> None:
    head = raw_head(HOOK_PATH, headers | {"Expect": "100-continue"})
    received = await raw_exchange(client, head)
    assert received.startswith(expected_head)
    assert b"100 Continue" not in received
    if expected_head == b"HTTP/1.1 413":
        error = error_of(received.split(b"\r\n\r\n", 1)[1])
        assert (413, error["code"], error["message"]) == TOO_LARGE
    if expected_head == b"HTTP/1.1 401":
        assert received.endswith(b"Brak lub niepoprawny token")
    assert rig.sessions() == []


@pytest.mark.parametrize("token_in_query", [False, True])
async def test_expect_continue_with_valid_token_gets_100_then_204(
    client: TestClient[Any, Any], rig: Rig, token_in_query: bool
) -> None:
    body = json.dumps(hook_body("UserPromptSubmit", prompt="p")).encode()
    headers = {"Content-Length": str(len(body)), "Expect": "100-continue"}
    path = f"{HOOK_PATH}?token={TOKEN}" if token_in_query else HOOK_PATH
    if not token_in_query:
        headers |= AUTH
    received = await raw_exchange(client, raw_head(path, headers), body)
    assert received.startswith(b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 204")
    assert [s["state"] for s in rig.sessions()] == ["working"]
