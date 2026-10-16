"""`POST /hooks/claude` endpoint (spec §7.12, §12): input of Claude Code hooks.

The hook body carries content (`prompt`, `message`, `tool_input`, `tool_response`, the transcript
path). The daemon takes from it only the five `ClaudeHook` fields. The rest does not leave
`parse_hook`: it does not reach the database, logs, topics, events, exceptions or responses. Error
messages and log entries consist solely of constants, the body length and the exception class name.

The token is checked by the middleware from `build_app` before the handler reads a single byte of
the body. Hooks are accepted also while locked (spec §6): this is data to the daemon, not from it.
"""

import json
from collections.abc import Callable
from typing import Any

import structlog
from aiohttp import web
from aiohttp.web_urldispatcher import _default_expect_handler

from zerknij.api.auth import UNAUTHORIZED_TEXT, request_authorized
from zerknij.api.server import error_response
from zerknij.modules.claude.sessions_logic import ClaudeHook

log = structlog.get_logger(__name__)

HOOK_PATH = "/hooks/claude"
# `PostToolUse` carries `tool_response`, usually under 1 MiB. Over the limit only this hook is lost.
MAX_HOOK_BODY_BYTES = 4 * 1024 * 1024
READ_CHUNK_BYTES = 64 * 1024

MAX_EVENT_CHARS = 64
MAX_SESSION_ID_CHARS = 128
MAX_CWD_CHARS = 4096
MAX_SOURCE_CHARS = 32
MAX_NOTIFICATION_TYPE_CHARS = 64


class HookRejected(Exception):
    """Rejected hook body. `message` is always a constant, never a fragment of the body."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


# (HTTP status, code, message): constants only.
BAD_JSON = (400, "bad_message", "Niepoprawny JSON")
NOT_OBJECT = (400, "bad_message", "Oczekiwano obiektu JSON")
BAD_EVENT = (400, "invalid_params", "hook_event_name: wymagany niepusty napis")
BAD_SESSION_ID = (400, "invalid_params", "session_id: wymagany napis 1–128 znaków")
TOO_LARGE = (413, "too_large", "Ciało hooka większe niż 4 MiB")

_INVALID = object()


def _short_text(value: Any, max_chars: int) -> str | None:
    """A string of at most `max_chars` characters; another type or a longer string means the
    field is missing.
    """
    return value if isinstance(value, str) and len(value) <= max_chars else None


def _decode(body: bytes) -> Any:
    """JSON from UTF-8 or `_INVALID`. The parser exception quotes the input, so it does not leave
    here.
    """
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        # ValueError covers JSONDecodeError (with the whole body in `doc`) and UnicodeDecodeError.
        return _INVALID


def parse_hook(body: bytes) -> ClaudeHook:
    """The five `ClaudeHook` fields from the hook body; the rest of the body is discarded. Raises
    `HookRejected`.

    `HookRejected` is created outside the `except` block, so it does not carry the parser exception
    as `__context__`.
    """
    payload = _decode(body)
    if payload is _INVALID:
        raise HookRejected(*BAD_JSON)
    if not isinstance(payload, dict):
        raise HookRejected(*NOT_OBJECT)
    event = payload.get("hook_event_name")
    if not isinstance(event, str) or not 1 <= len(event) <= MAX_EVENT_CHARS:
        raise HookRejected(*BAD_EVENT)
    session_id = payload.get("session_id")
    if (
        not isinstance(session_id, str)
        or not 1 <= len(session_id) <= MAX_SESSION_ID_CHARS
        or not session_id.isprintable()
    ):
        raise HookRejected(*BAD_SESSION_ID)
    source = None
    if event == "SessionStart":
        source = _short_text(payload.get("source"), MAX_SOURCE_CHARS)
    notification_type = None
    if event == "Notification":
        notification_type = _short_text(
            payload.get("notification_type"), MAX_NOTIFICATION_TYPE_CHARS
        )
    return ClaudeHook(
        event=event,
        session_id=session_id,
        cwd=_short_text(payload.get("cwd"), MAX_CWD_CHARS),
        source=source,
        notification_type=notification_type,
    )


async def _read_capped(request: web.Request) -> tuple[bytes | None, int]:
    """Body of at most `MAX_HOOK_BODY_BYTES` and the byte count; None: the body is over the limit.

    aiohttp's default `client_max_size` (1 MiB) applies to `request.read()`, so for this route we
    count bytes ourselves, stopping the read right after the limit is exceeded. aiohttp discards the
    rest of the body after the response, without buffering it.
    """
    declared = request.content_length
    if declared is not None and declared > MAX_HOOK_BODY_BYTES:
        return None, declared
    body = bytearray()
    async for chunk in request.content.iter_chunked(READ_CHUNK_BYTES):
        body += chunk
        if len(body) > MAX_HOOK_BODY_BYTES:
            return None, len(body)
    return bytes(body), len(body)


def claude_hook_routes(sink: Callable[[ClaudeHook], None]) -> list[web.RouteDef]:
    """The `POST /hooks/claude` route for `build_app(extra_routes=…)`; `sink` receives every hook.

    aiohttp answers `Expect: 100-continue` before the middlewares, so the `Expect` handler checks
    the token itself (the same one `build_app` stores under `API_TOKEN_KEY`).
    """

    async def expect(request: web.Request) -> web.StreamResponse | None:
        """Wrong token or `Content-Length` over the limit: a response instead of `100 Continue`.

        The client then does not send the body. Otherwise aiohttp's default handling (`100
        Continue`).
        """
        if not request_authorized(request):
            return web.Response(status=401, text=UNAUTHORIZED_TEXT)
        declared = request.content_length
        if declared is not None and declared > MAX_HOOK_BODY_BYTES:
            log.info("claude_hook_rejected", code=TOO_LARGE[1], body_bytes=declared)
            return error_response(TOO_LARGE[1], TOO_LARGE[2], status=TOO_LARGE[0])
        await _default_expect_handler(request)
        return None

    async def handle(request: web.Request) -> web.StreamResponse:
        body, body_bytes = await _read_capped(request)
        try:
            if body is None:
                raise HookRejected(*TOO_LARGE)
            hook = parse_hook(body)
        except HookRejected as rejected:
            log.info("claude_hook_rejected", code=rejected.code, body_bytes=body_bytes)
            return error_response(rejected.code, rejected.message, status=rejected.status)
        log.debug("claude_hook", hook_event=hook.event, session_id=hook.session_id)
        try:
            # Synchronously: the event is in the EventBus before 204 leaves the handler.
            sink(hook)
        except Exception as exc:
            # Without exc_info: the traceback and exception text could carry data beyond the
            # constants.
            name = type(exc).__name__
            log.error("claude_hook_failed", error=name)
            return error_response("failed", f"Błąd obsługi hooka ({name})", status=500)
        return web.Response(status=204)

    return [web.post(HOOK_PATH, handle, expect_handler=expect)]
