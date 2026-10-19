"""A long-lived, passive connection to the Codex daemon: thread statuses for `codex_sessions`.

The TUI hosts its threads in a shared daemon whose socket is
`<codex_home>/app-server-control/app-server-control.sock`, carrying WebSocket (D0, L8: aiohttp's
`UnixConnector` and the URL `ws://localhost/`). Each message is one JSON-RPC object. The watcher
sends `initialize` (opting out of the content-bearing broadcasts) and `initialized`, and nothing
else: it never answers a server request. From what arrives it reads only `method`, and
`params.threadId` with `params.status.type`/`activeFlags` (`thread/status/changed`) or
`params.threadId` (`thread/closed`); a response, a request, any other method, a malformed message
or one over `MAX_MESSAGE_BYTES` is dropped unread.

Message content never reaches a log: lines are the connected and lost transitions with an
exception class name. `run` never raises (only cancellation ends it); after a lost connection or
a failed attempt it calls `on_lost` and retries, `RETRY_FAST_ATTEMPTS` times `RETRY_FAST_S` apart
and then every `RETRY_SLOW_S`, counting from the last successful handshake.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import aiohttp
import structlog

from zerknij.modules.codex.sessions_logic import ThreadStatus

log = structlog.get_logger(__name__)

SOCKET_DIR = "app-server-control"
SOCKET_NAME = "app-server-control.sock"
URL = "ws://localhost/"
RETRY_FAST_S = 5.0
RETRY_FAST_ATTEMPTS = 12
RETRY_SLOW_S = 60.0
MAX_MESSAGE_BYTES = 1024 * 1024
# What aiohttp buffers at most for one message: a larger one fails the connection (a reconnect),
# one between the limits is read and dropped, so the connection and the flags survive it.
FRAME_LIMIT_BYTES = 16 * MAX_MESSAGE_BYTES
HANDSHAKE_TIMEOUT_S = 10.0
# How long closing waits for the daemon's close frame; well within the supervisor's stop budget.
CLOSE_TIMEOUT_S = 1.0
CLIENT_NAME = "zerknij"
STATUS_CHANGED = "thread/status/changed"
THREAD_CLOSED = "thread/closed"
# Broadcasts that carry content (a thread's preview, its name; D0, L8): not even sent to us.
OPT_OUT_METHODS = ("thread/started", "thread/name/updated")
_INITIALIZE_ID = 1
_CLOSED_TYPES = frozenset(
    {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED}
)

Sleep = Callable[[float], Awaitable[None]]


def daemon_socket(codex_home: Path) -> Path:
    return codex_home / SOCKET_DIR / SOCKET_NAME


def retry_delay(failures: int) -> float:
    """The wait before the next attempt after `failures` (≥ 1) since the last handshake."""
    return RETRY_FAST_S if failures <= RETRY_FAST_ATTEMPTS else RETRY_SLOW_S


class HandshakeError(Exception):
    """The daemon rejected `initialize` or closed the connection during the handshake."""


@dataclass(frozen=True)
class DaemonProbe:
    outcome: Literal["connected", "missing", "failed"]
    error: str | None = None  # the exception class name of a failure


def _error_name(exc: BaseException) -> str:
    if isinstance(exc, aiohttp.ClientConnectorError):
        return type(exc.os_error).__name__
    return type(exc).__name__


def _is_missing(exc: BaseException) -> bool:
    return isinstance(exc, aiohttp.ClientConnectorError) and isinstance(
        exc.os_error, FileNotFoundError
    )


def _cancel_requested() -> bool:
    """Whether this task was cancelled from outside, rather than a CancelledError leaking."""
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


def _decode(text: str) -> dict[str, Any] | None:
    """A JSON object of at most `MAX_MESSAGE_BYTES`, else None (never logged)."""
    if len(text) > MAX_MESSAGE_BYTES or len(text.encode()) > MAX_MESSAGE_BYTES:
        return None
    try:
        message = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return message if isinstance(message, dict) else None


def _thread_id(params: Any) -> str | None:
    if not isinstance(params, dict):
        return None
    thread_id = params.get("threadId")
    return thread_id if isinstance(thread_id, str) and thread_id else None


def _status(params: Any) -> ThreadStatus | None:
    status = params.get("status") if isinstance(params, dict) else None
    if not isinstance(status, dict):
        return None
    status_type = status.get("type")
    flags = status.get("activeFlags", [])
    if not isinstance(status_type, str) or not isinstance(flags, list):
        return None
    if not all(isinstance(flag, str) for flag in flags):
        return None
    return ThreadStatus(status_type, frozenset(flags))


def _initialize(client_version: str) -> dict[str, Any]:
    return {
        "id": _INITIALIZE_ID,
        "method": "initialize",
        "params": {
            "clientInfo": {"name": CLIENT_NAME, "version": client_version},
            "capabilities": {"optOutNotificationMethods": list(OPT_OUT_METHODS)},
        },
    }


async def _handshake(ws: aiohttp.ClientWebSocketResponse, client_version: str) -> None:
    """`initialize`, its response (other messages before it are dropped), `initialized`."""
    await ws.send_json(_initialize(client_version))
    while True:
        received = await ws.receive()
        if received.type in _CLOSED_TYPES or received.type == aiohttp.WSMsgType.ERROR:
            raise HandshakeError
        if received.type != aiohttp.WSMsgType.TEXT:
            continue
        message = _decode(received.data)
        if message is None or "method" in message:
            continue
        response_id = message.get("id")
        if type(response_id) is not int or response_id != _INITIALIZE_ID:
            continue
        if "result" not in message:
            raise HandshakeError
        break
    await ws.send_json({"method": "initialized"})


@asynccontextmanager
async def _connection(
    socket: Path, client_version: str, timeout_s: float
) -> AsyncIterator[aiohttp.ClientWebSocketResponse]:
    """An open, initialized connection; closed on exit, cancellation included."""
    connector = aiohttp.UnixConnector(path=str(socket))
    async with aiohttp.ClientSession(connector=connector) as http:
        async with asyncio.timeout(timeout_s):
            ws = await http.ws_connect(
                URL,
                max_msg_size=FRAME_LIMIT_BYTES,
                timeout=aiohttp.ClientWSTimeout(ws_close=CLOSE_TIMEOUT_S),
            )
        async with ws:
            async with asyncio.timeout(timeout_s):
                await _handshake(ws, client_version)
            yield ws


class CodexDaemonWatcher:
    def __init__(
        self,
        socket: Path,
        *,
        on_status: Callable[[str, ThreadStatus], None],
        on_closed: Callable[[str], None],
        on_lost: Callable[[], None],
        client_version: str,
        sleep: Sleep = asyncio.sleep,
        handshake_timeout_s: float = HANDSHAKE_TIMEOUT_S,
    ) -> None:
        self._socket = socket
        self._on_status = on_status
        self._on_closed = on_closed
        self._on_lost = on_lost
        self._client_version = client_version
        self._sleep = sleep
        self._handshake_timeout_s = handshake_timeout_s

    async def run(self) -> None:
        """Watches until cancelled; never raises anything else."""
        failures = 0
        down_logged = False
        while True:
            connected = False
            error: str | None = None
            try:
                async with _connection(
                    self._socket, self._client_version, self._handshake_timeout_s
                ) as ws:
                    connected = True
                    failures = 0
                    down_logged = False
                    log.info("codex_daemon_connected")
                    error = await self._listen(ws)
            except asyncio.CancelledError:
                if _cancel_requested():
                    raise
                error = "CancelledError"  # leaked from inside, not a stop: keep watching
            except Exception as exc:
                error = _error_name(exc)
            if connected:
                log.info("codex_daemon_lost", error=error)
                down_logged = True
            elif not down_logged:
                log.info("codex_daemon_unavailable", error=error)
                down_logged = True
            self._lost()
            failures += 1
            await self._sleep(retry_delay(failures))

    def _lost(self) -> None:
        try:
            self._on_lost()
        except Exception as exc:
            log.warning("codex_daemon_on_lost_failed", error=type(exc).__name__)

    async def _listen(self, ws: aiohttp.ClientWebSocketResponse) -> str | None:
        """Until the connection ends; the exception class name of an error, if any."""
        while True:
            received = await ws.receive()
            if received.type == aiohttp.WSMsgType.TEXT:
                self._handle(received.data)
            elif received.type == aiohttp.WSMsgType.ERROR:
                return _error_name(received.data) if received.data is not None else None
            elif received.type in _CLOSED_TYPES:
                return None

    def _handle(self, text: str) -> None:
        message = _decode(text)
        if message is None or "id" in message:
            return  # unreadable, a response or a server request (never answered)
        method = message.get("method")
        if method == STATUS_CHANGED:
            params = message.get("params")
            thread_id, status = _thread_id(params), _status(params)
            if thread_id is not None and status is not None:
                self._on_status(thread_id, status)
        elif method == THREAD_CLOSED:
            thread_id = _thread_id(message.get("params"))
            if thread_id is not None:
                self._on_closed(thread_id)


async def probe_daemon(socket: Path, *, client_version: str, timeout_s: float = 2.0) -> DaemonProbe:
    """One connection and handshake for `doctor`; a missing socket is `missing`, not a failure."""
    try:
        async with _connection(socket, client_version, timeout_s):
            pass
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        if _is_missing(exc):
            return DaemonProbe("missing")
        return DaemonProbe("failed", _error_name(exc))
    return DaemonProbe("connected")
