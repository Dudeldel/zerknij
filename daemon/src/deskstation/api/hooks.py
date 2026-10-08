"""Endpoint `POST /hooks/claude` (spec §7.12, §12): wejście hooków Claude Code.

Ciało hooka niesie treść (`prompt`, `message`, `tool_input`, `tool_response`, ścieżkę
transkryptu). Daemon bierze z niego tylko pięć pól `ClaudeHook`. Reszta nie wychodzi poza
`parse_hook`: nie trafia do bazy, logów, tematów, zdarzeń, wyjątków ani odpowiedzi. Komunikaty
błędów i wpisy w logu składają się wyłącznie ze stałych, długości ciała i nazwy klasy wyjątku.

Token sprawdza middleware z `build_app`, zanim handler przeczyta choć bajt ciała. Hooki są
przyjmowane także przy blokadzie (spec §6): to dane do daemona, a nie od niego.
"""

import json
from collections.abc import Callable
from typing import Any

import structlog
from aiohttp import web
from aiohttp.web_urldispatcher import _default_expect_handler

from deskstation.api.auth import UNAUTHORIZED_TEXT, request_authorized
from deskstation.api.server import error_response
from deskstation.sources.claude_sessions_logic import ClaudeHook

log = structlog.get_logger(__name__)

HOOK_PATH = "/hooks/claude"
# `PostToolUse` niesie `tool_response`, zwykle poniżej 1 MiB. Ponad limit ginie tylko ten hook.
MAX_HOOK_BODY_BYTES = 4 * 1024 * 1024
READ_CHUNK_BYTES = 64 * 1024

MAX_EVENT_CHARS = 64
MAX_SESSION_ID_CHARS = 128
MAX_CWD_CHARS = 4096
MAX_SOURCE_CHARS = 32
MAX_NOTIFICATION_TYPE_CHARS = 64


class HookRejected(Exception):
    """Odrzucone ciało hooka. `message` to zawsze stała, nigdy fragment ciała."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


# (status HTTP, kod, komunikat): same stałe.
BAD_JSON = (400, "bad_message", "Niepoprawny JSON")
NOT_OBJECT = (400, "bad_message", "Oczekiwano obiektu JSON")
BAD_EVENT = (400, "invalid_params", "hook_event_name: wymagany niepusty napis")
BAD_SESSION_ID = (400, "invalid_params", "session_id: wymagany napis 1–128 znaków")
TOO_LARGE = (413, "too_large", "Ciało hooka większe niż 4 MiB")

_INVALID = object()


def _short_text(value: Any, max_chars: int) -> str | None:
    """Napis najwyżej `max_chars` znaków; inny typ albo dłuższy napis to brak pola."""
    return value if isinstance(value, str) and len(value) <= max_chars else None


def _decode(body: bytes) -> Any:
    """JSON z UTF-8 albo `_INVALID`. Wyjątek parsera cytuje wejście, więc nie wychodzi stąd."""
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        # ValueError obejmuje JSONDecodeError (z całym ciałem w `doc`) i UnicodeDecodeError.
        return _INVALID


def parse_hook(body: bytes) -> ClaudeHook:
    """Pięć pól `ClaudeHook` z ciała hooka; reszta ciała jest odrzucana. Rzuca `HookRejected`.

    `HookRejected` powstaje poza blokiem `except`, więc nie niesie wyjątku parsera jako
    `__context__`.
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
    """Ciało najwyżej `MAX_HOOK_BODY_BYTES` i liczba bajtów; None: ciało ponad limit.

    Domyślny `client_max_size` aiohttp (1 MiB) dotyczy `request.read()`, więc dla tej trasy
    liczymy bajty sami, przerywając odczyt tuż po przekroczeniu limitu. Resztę ciała aiohttp
    odrzuca po odpowiedzi, nie buforując jej.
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
    """Trasa `POST /hooks/claude` dla `build_app(extra_routes=…)`; `sink` dostaje każdy hook.

    aiohttp odpowiada na `Expect: 100-continue` przed middleware'ami, więc obsługa `Expect`
    sprawdza token sama (ten sam, który `build_app` zapisuje pod `API_TOKEN_KEY`).
    """

    async def expect(request: web.Request) -> web.StreamResponse | None:
        """Zły token albo `Content-Length` ponad limit: odpowiedź zamiast `100 Continue`.

        Klient nie wysyła wtedy ciała. Inaczej domyślna obsługa aiohttp (`100 Continue`).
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
            # Synchronicznie: zdarzenie jest w EventBus, zanim 204 opuści handler.
            sink(hook)
        except Exception as exc:
            # Bez exc_info: traceback i treść wyjątku mogłyby nieść dane spoza stałych.
            name = type(exc).__name__
            log.error("claude_hook_failed", error=name)
            return error_response("failed", f"Błąd obsługi hooka ({name})", status=500)
        return web.Response(status=204)

    return [web.post(HOOK_PATH, handle, expect_handler=expect)]
