"""`pactl` with a timeout: default microphone mute and server events (spec §7.14).

No shell, stdin on /dev/null, every call with `LC_ALL=C` (in a Polish locale `pactl` could
translate its output, and the parser reads the English `Mute: yes` and
`Event 'change' on source #3`).
`PactlError` messages go to `health` (visible while locked) and to action responses, so they
consist only of constants and the exit code; stderr (up to 500 characters) goes only to the log.
"""

import asyncio
import contextlib
import os
import re
import subprocess
from types import TracebackType
from typing import Literal, Self

import structlog

log = structlog.get_logger(__name__)

PACTL = "pactl"  # a module constant, so tests can substitute a stub
PACTL_TIMEOUT_S = 5.0
PACTL_ENV: dict[str, str] = {"LC_ALL": "C"}
DEFAULT_SOURCE = "@DEFAULT_SOURCE@"
STDERR_LOG_CHARS = 500
# After `terminate` we wait this long for `pactl subscribe` to exit, then `kill`.
_TERMINATE_GRACE_S = 1.0
# After EOF we wait this long for the process exit code.
_EXIT_CODE_WAIT_S = 1.0

_EVENT_RE = re.compile(r"^Event '[a-z]+' on (source|server) #")
_MUTE_VALUES = {"Mute: yes": True, "Mute: no": False}


class PactlError(Exception):
    """Failed to call `pactl`; the message is built from constants."""

    def __init__(self, message: str, *, missing: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.missing = missing


def _env() -> dict[str, str]:
    return {**os.environ, **PACTL_ENV}


def _missing(exc: OSError) -> PactlError:
    log.warning("pactl_spawn_failed", error=type(exc).__name__)
    return PactlError("pactl: brak programu", missing=True)


async def _pactl(*args: str) -> str:
    try:
        process = await asyncio.create_subprocess_exec(
            PACTL,
            *args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_env(),
        )
    except OSError as exc:
        raise _missing(exc) from exc
    try:
        async with asyncio.timeout(PACTL_TIMEOUT_S):
            stdout, stderr = await process.communicate()
    except TimeoutError as exc:
        # `communicate` interrupted by a timeout leaves the process alive: kill and reap.
        await _kill(process)
        raise PactlError(f"pactl: brak odpowiedzi w {PACTL_TIMEOUT_S:g} s") from exc
    except BaseException:  # action cancellation (action limit, daemon stop)
        await _kill(process)
        raise
    if process.returncode != 0:
        log.warning(
            "pactl_failed",
            args=list(args),
            code=process.returncode,
            stderr=stderr.decode(errors="replace")[:STDERR_LOG_CHARS],
        )
        raise PactlError(f"pactl: kod wyjścia {process.returncode}")
    return stdout.decode(errors="replace")


async def _kill(process: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError):
        process.kill()
    await process.wait()


async def get_default_source() -> str:
    name = (await _pactl("get-default-source")).strip()
    if not name:
        raise PactlError("pactl: brak domyślnego źródła dźwięku")
    return name


async def get_source_mute() -> bool:
    output = (await _pactl("get-source-mute", DEFAULT_SOURCE)).strip()
    muted = _MUTE_VALUES.get(output)
    if muted is None:
        raise PactlError("pactl: nieoczekiwane wyjście")
    return muted


async def set_source_mute(value: bool | Literal["toggle"]) -> None:
    arg = "toggle" if value == "toggle" else ("1" if value else "0")
    await _pactl("set-source-mute", DEFAULT_SOURCE, arg)


def _decode(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace").rstrip("\n")


def is_relevant_event(line: str) -> bool:
    """Whether a `pactl subscribe` event may change the mute state or the default source."""
    return _EVENT_RE.match(line) is not None


class PactlSubscription:
    """`pactl subscribe` as a long-running process; leaving the context kills and reaps the
    process."""

    def __init__(self) -> None:
        self._process: asyncio.subprocess.Process | None = None

    async def __aenter__(self) -> Self:
        try:
            self._process = await asyncio.create_subprocess_exec(
                PACTL,
                "subscribe",
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=_env(),
            )
        except OSError as exc:
            raise _missing(exc) from exc
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        process = self._process
        if process is None:
            return
        try:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.terminate()
                async with asyncio.timeout(_TERMINATE_GRACE_S):
                    await process.wait()
        except TimeoutError:
            pass
        finally:
            # Also on a second cancellation while waiting: the process does not stay alive.
            if process.returncode is None:
                await _kill(process)

    @property
    def pid(self) -> int:
        assert self._process is not None
        return self._process.pid

    @property
    def returncode(self) -> int | None:
        return None if self._process is None else self._process.returncode

    async def readline(self) -> str | None:
        """Next line without `\\n`; `None` after EOF (exit code known if the process already
        exited).

        A line longer than the stream buffer limit is discarded: the return is an empty string, and
        the source does not fall over on one event (the rest of the line is not an event either).
        """
        process = self._process
        assert process is not None
        assert process.stdout is not None
        try:
            raw = await process.stdout.readline()
        except ValueError:
            return ""
        if not raw:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(_EXIT_CODE_WAIT_S):
                    await process.wait()
            return None
        return _decode(raw)

    async def drain_ready(self) -> list[str]:
        """Lines already in the buffer, without waiting for new ones (EOF will be reported by the
        next `readline`).
        """
        process = self._process
        assert process is not None
        assert process.stdout is not None
        lines: list[str] = []
        while True:
            try:
                # With a full line in the buffer `readline` does not hang; otherwise `timeout(0)`
                # interrupts it, and the data stays in the buffer.
                async with asyncio.timeout(0):
                    raw = await process.stdout.readline()
            except TimeoutError:
                break
            except ValueError:
                continue  # line over the limit: discarded
            if not raw:
                break
            lines.append(_decode(raw))
        return lines
