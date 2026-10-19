"""A short-lived `codex app-server` over stdio, and `codex --version`.

The exchange (framing confirmed on codex-cli 0.159.3): one JSON object per line on stdin and
stdout. The client sends `initialize` (id 1), the `initialized` notification and one request
(id 2); notifications and messages with other ids are skipped. Then it closes stdin and kills
the child's whole process group: the app-server starts `git` children of its own. The whole
exchange is limited to `timeout_s`; the group is killed also on every error and on cancellation.

`SourceFailure` messages go to the `health` topic, visible also while locked, so they are
constants (plus an integer error code or an exception class name). Nothing the app-server
writes reaches a message or a log: stderr goes to `/dev/null`, and a malformed message is logged
by its key path and type name only. The logged-out error is recognized by its code and a fixed
phrase, compared and never copied.
"""

import asyncio
import json
import os
from collections.abc import Sequence
from importlib import metadata
from pathlib import Path
from typing import Any

import structlog

from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.platform.processes import group_spawn_kwargs, kill_group

log = structlog.get_logger(__name__)

APP_SERVER_TIMEOUT_S = 10.0
MAX_LINE_BYTES = 1024 * 1024
VERSION_CHARS = 64

NOT_FOUND = "Codex: nie znaleziono programu"
TIMEOUT = "Codex: TimeoutError"
NOT_LOGGED_IN = "Codex: brak logowania"
EXITED = "Codex: app-server zakończył się"
TOO_LONG = "Codex: za długa odpowiedź"
BAD_RESPONSE = "Codex: nieoczekiwany kształt odpowiedzi"

# A logged-out account: JSON-RPC's generic "Invalid Request" with this phrase in the message.
_LOGGED_OUT_CODE = -32600
_LOGGED_OUT_PHRASE = "authentication required"
_INT32 = range(-(2**31), 2**31)
_INITIALIZE_ID = 1
_REQUEST_ID = 2
# How long after killing the group we wait for the child to be reaped and stdout to close.
_DRAIN_TIMEOUT_S = 2.0
_READ_CHUNK = 64 * 1024
_VERSION_KEEP_BYTES = 4096


def app_server_error(code: int) -> str:
    return f"Codex: błąd app-server ({code})"


def _client_version() -> str:
    try:
        return metadata.version("zerknij")
    except metadata.PackageNotFoundError:
        return "0"


class _BadMessage(Exception):
    """A message of an unexpected shape: only its key path and type name go further."""

    def __init__(self, path: str, value: Any) -> None:
        super().__init__(path)
        self.path = path
        self.type_name = type(value).__name__


def _bad_response(path: str, type_name: str) -> SourceFailure:
    log.warning("codex_app_server_parse_error", path=path, type=type_name)
    return SourceFailure(ErrorKind.INTERNAL, BAD_RESPONSE)


def _reject_constant(_name: str) -> Any:
    """`NaN` and `Infinity` are not JSON, yet `json.loads` accepts them by default."""
    raise ValueError


async def _spawn(
    argv: list[str], *, env: dict[str, str] | None, stdin: int
) -> asyncio.subprocess.Process:
    try:
        return await asyncio.create_subprocess_exec(
            *argv,
            stdin=stdin,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
            limit=MAX_LINE_BYTES,
            # Own group: the app-server (and the npm launcher before it) starts children.
            **group_spawn_kwargs(),
        )
    except FileNotFoundError:
        log.warning("codex_failed", reason="spawn", error="FileNotFoundError")
        raise SourceFailure(ErrorKind.CONFIG, NOT_FOUND) from None
    except OSError as exc:
        log.warning("codex_failed", reason="spawn", error=type(exc).__name__)
        raise SourceFailure(ErrorKind.CONFIG, f"Codex: {type(exc).__name__}") from None


async def _drain(stream: asyncio.StreamReader) -> None:
    while await stream.read(_READ_CHUNK):
        pass


async def _cleanup(process: asyncio.subprocess.Process) -> None:
    assert process.stdout is not None
    # Reading to EOF closes the pipe transport (otherwise `__del__` raises ResourceWarning);
    # after killing the group EOF comes right away. The limit is for a descendant outside the
    # group (setsid).
    try:
        async with asyncio.timeout(_DRAIN_TIMEOUT_S):
            await asyncio.gather(process.wait(), _drain(process.stdout))
    except TimeoutError:
        log.warning("codex_failed", reason="pipes_not_closed")


async def _stop(process: asyncio.subprocess.Process) -> None:
    """Closes stdin, kills the whole group and reaps the child; a cancellation does not
    interrupt it.

    The group is killed whatever the child's state: the child may have exited while its own
    children (`git`, or the app-server under the npm launcher) still run. While anyone in the
    group is alive the kernel does not release its PGID, so the signal cannot hit a foreign
    process.
    """
    if process.stdin is not None:
        process.stdin.close()
    kill_group(process)
    cleanup = asyncio.ensure_future(_cleanup(process))
    try:
        await asyncio.shield(cleanup)
    except asyncio.CancelledError:
        await cleanup
        raise


async def _send(process: asyncio.subprocess.Process, message: dict[str, Any]) -> None:
    assert process.stdin is not None
    process.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
    try:
        await process.stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        log.warning("codex_failed", reason="exited")
        raise SourceFailure(ErrorKind.INTERNAL, EXITED) from None


async def _read_message(stdout: asyncio.StreamReader) -> Any:
    try:
        line = await stdout.readuntil(b"\n")
    except asyncio.IncompleteReadError:
        log.warning("codex_failed", reason="exited")
        raise SourceFailure(ErrorKind.INTERNAL, EXITED) from None
    except asyncio.LimitOverrunError:
        log.warning("codex_failed", reason="too_long")
        raise SourceFailure(ErrorKind.INTERNAL, TOO_LONG) from None
    try:
        return json.loads(line, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise _bad_response("$", type(exc).__name__) from None


def _is_id(value: Any, expected: int) -> bool:
    return type(value) is int and value == expected


def _error_failure(error: Any) -> SourceFailure:
    if not isinstance(error, dict):
        raise _BadMessage("error", error)
    code = error.get("code")
    if type(code) is not int or code not in _INT32:
        raise _BadMessage("error.code", code)
    text = error.get("message")
    if code == _LOGGED_OUT_CODE and isinstance(text, str) and _LOGGED_OUT_PHRASE in text:
        log.warning("codex_failed", reason="not_logged_in")
        return SourceFailure(ErrorKind.AUTH, NOT_LOGGED_IN)
    log.warning("codex_failed", reason="error", code=code)
    return SourceFailure(ErrorKind.UNAVAILABLE, app_server_error(code))


async def _response(stdout: asyncio.StreamReader, request_id: int) -> dict[str, Any]:
    """The `result` of the response to `request_id`; notifications and other ids are skipped."""
    while True:
        message = await _read_message(stdout)
        try:
            if not isinstance(message, dict):
                raise _BadMessage("$", message)
            if "method" in message or not _is_id(message.get("id"), request_id):
                continue
            if "error" in message:
                raise _error_failure(message["error"])
            result = message.get("result")
            if not isinstance(result, dict):
                raise _BadMessage("result", result)
            return result
        except _BadMessage as exc:
            raise _bad_response(exc.path, exc.type_name) from None


class AppServerClient:
    """One `codex app-server` per call, with `CODEX_HOME` set when `codex_home` is configured."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        codex_home: Path | None,
        timeout_s: float = APP_SERVER_TIMEOUT_S,
    ) -> None:
        self._command = list(command)
        self._codex_home = codex_home
        self._timeout_s = timeout_s

    async def rate_limits(self) -> dict[str, Any]:
        """The `result` of `account/rateLimits/read`."""
        return await self._call("account/rateLimits/read", None)

    async def hooks_list(self, cwd: Path) -> dict[str, Any]:
        """The `result` of `hooks/list` for `cwd`."""
        return await self._call("hooks/list", {"cwds": [str(cwd)]})

    async def _call(self, method: str, params: dict[str, Any] | None) -> dict[str, Any]:
        env = None
        if self._codex_home is not None:
            env = {**os.environ, "CODEX_HOME": str(self._codex_home)}
        argv = [*self._command, "app-server"]
        process = await _spawn(argv, env=env, stdin=asyncio.subprocess.PIPE)
        try:
            async with asyncio.timeout(self._timeout_s):
                return await self._exchange(process, method, params)
        except TimeoutError:
            log.warning("codex_failed", reason="timeout")
            raise SourceFailure(ErrorKind.UNAVAILABLE, TIMEOUT) from None
        finally:
            await _stop(process)

    async def _exchange(
        self, process: asyncio.subprocess.Process, method: str, params: dict[str, Any] | None
    ) -> dict[str, Any]:
        assert process.stdout is not None
        client_info = {"name": "zerknij", "version": _client_version()}
        await _send(
            process,
            {"id": _INITIALIZE_ID, "method": "initialize", "params": {"clientInfo": client_info}},
        )
        await _response(process.stdout, _INITIALIZE_ID)
        await _send(process, {"method": "initialized"})
        request: dict[str, Any] = {"id": _REQUEST_ID, "method": method}
        if params is not None:
            request["params"] = params
        await _send(process, request)
        return await _response(process.stdout, _REQUEST_ID)


async def _read_kept(stream: asyncio.StreamReader) -> bytes:
    """The first bytes of the output; the rest is read and discarded so the pipe never fills."""
    kept = b""
    while chunk := await stream.read(_READ_CHUNK):
        if len(kept) < _VERSION_KEEP_BYTES:
            kept += chunk[: _VERSION_KEEP_BYTES - len(kept)]
    return kept


async def codex_version(command: Sequence[str], *, timeout_s: float = APP_SERVER_TIMEOUT_S) -> str:
    """The first line of `codex --version`, as printable ASCII of at most 64 characters."""
    process = await _spawn([*command, "--version"], env=None, stdin=asyncio.subprocess.DEVNULL)
    assert process.stdout is not None
    try:
        async with asyncio.timeout(timeout_s):
            output = await _read_kept(process.stdout)
            code = await process.wait()
    except TimeoutError:
        log.warning("codex_failed", reason="timeout")
        raise SourceFailure(ErrorKind.UNAVAILABLE, TIMEOUT) from None
    finally:
        await _stop(process)
    if code != 0:
        log.warning("codex_failed", reason="exit_code", code=code)
        raise SourceFailure(ErrorKind.INTERNAL, EXITED)
    first = output.split(b"\n", 1)[0].decode("ascii", "ignore")
    version = "".join(char for char in first if " " <= char <= "~").strip()[:VERSION_CHARS].rstrip()
    if not version:
        raise _bad_response("$", "str")
    return version
