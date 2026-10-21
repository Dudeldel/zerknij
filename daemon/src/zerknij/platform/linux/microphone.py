"""Microphone on Linux (spec §7.14): `pactl` with a timeout, default source mute and server events.

No shell, stdin on /dev/null, every call with `LC_ALL=C` (in a Polish locale `pactl` could
translate its output, and the parser reads the English `Mute: yes` and
`Event 'change' on source #3`).
`MicrophoneError` messages consist only of constants and the exit code; stderr (up to 500
characters) goes only to the log.
"""

import sys

assert sys.platform == "linux"

import asyncio
import contextlib
import os
import re
import subprocess
from contextlib import AbstractAsyncContextManager
from types import TracebackType
from typing import Literal, Self

import structlog

from zerknij.platform.microphone import MicrophoneError

log = structlog.get_logger(__name__)

_PACTL_ENV: dict[str, str] = {"LC_ALL": "C"}
_DEFAULT_SOURCE = "@DEFAULT_SOURCE@"
_STDERR_LOG_CHARS = 500
# After `terminate` we wait this long for `pactl subscribe` to exit, then `kill`.
_TERMINATE_GRACE_S = 1.0
# After EOF we wait this long for the process exit code.
_EXIT_CODE_WAIT_S = 1.0

_EVENT_RE = re.compile(r"^Event '[a-z]+' on (source|server) #")
_MUTE_VALUES = {"Mute: yes": True, "Mute: no": False}


def _env() -> dict[str, str]:
    return {**os.environ, **_PACTL_ENV}


def _missing(exc: OSError) -> MicrophoneError:
    log.warning("pactl_spawn_failed", error=type(exc).__name__)
    return MicrophoneError("pactl: brak programu", missing=True)


async def _kill(process: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError):
        process.kill()
    await process.wait()


def _decode(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace").rstrip("\n")


def _is_relevant_event(line: str) -> bool:
    """Whether a `pactl subscribe` event may change the mute state or the default source."""
    return _EVENT_RE.match(line) is not None


class LinuxMicrophone:
    """The default PulseAudio/PipeWire source through `pactl`."""

    def __init__(self, *, pactl: str = "pactl", timeout_s: float = 5.0) -> None:
        self._pactl_program = pactl
        self._timeout_s = timeout_s

    async def default_source(self) -> str:
        name = (await self._pactl("get-default-source")).strip()
        if not name:
            raise MicrophoneError("pactl: brak domyślnego źródła dźwięku")
        return name

    async def is_muted(self) -> bool:
        output = (await self._pactl("get-source-mute", _DEFAULT_SOURCE)).strip()
        muted = _MUTE_VALUES.get(output)
        if muted is None:
            raise MicrophoneError("pactl: nieoczekiwane wyjście")
        return muted

    async def set_muted(self, value: bool | Literal["toggle"]) -> None:
        arg = "toggle" if value == "toggle" else ("1" if value else "0")
        await self._pactl("set-source-mute", _DEFAULT_SOURCE, arg)

    def changes(self) -> "_Changes":
        return _Changes(_Subscription(self._pactl_program))

    async def _pactl(self, *args: str) -> str:
        try:
            process = await asyncio.create_subprocess_exec(
                self._pactl_program,
                *args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=_env(),
            )
        except OSError as exc:
            raise _missing(exc) from exc
        try:
            async with asyncio.timeout(self._timeout_s):
                stdout, stderr = await process.communicate()
        except TimeoutError as exc:
            # `communicate` interrupted by a timeout leaves the process alive: kill and reap.
            await _kill(process)
            raise MicrophoneError(f"pactl: brak odpowiedzi w {self._timeout_s:g} s") from exc
        except BaseException:  # action cancellation (action limit, daemon stop)
            await _kill(process)
            raise
        if process.returncode != 0:
            log.warning(
                "pactl_failed",
                args=list(args),
                code=process.returncode,
                stderr=stderr.decode(errors="replace")[:_STDERR_LOG_CHARS],
            )
            raise MicrophoneError(f"pactl: kod wyjścia {process.returncode}")
        return stdout.decode(errors="replace")


class _Changes(AbstractAsyncContextManager["_Changes"]):
    """`pactl subscribe` as change notifications: one per relevant event and the burst after it.

    Waiting for the next change may be interrupted (e.g. by a timeout) without losing events:
    unread lines stay in the pipe buffer.
    """

    def __init__(self, subscription: "_Subscription") -> None:
        self._subscription = subscription
        self._ended = False
        self._exit_code: int | None = None

    async def __aenter__(self) -> Self:
        await self._subscription.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self._subscription.__aexit__(exc_type, exc, tb)
        if exc_type is None and self._ended:
            code = self._exit_code
            detail = "brak kodu wyjścia" if code is None else f"kod {code}"
            raise MicrophoneError(f"pactl subscribe zakończył się ({detail})")

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> None:
        while True:
            line = await self._subscription.readline()
            if line is None:
                self._ended = True
                self._exit_code = self._subscription.returncode
                raise StopAsyncIteration
            if _is_relevant_event(line):
                # A burst of events is one change: the rest of the buffer is already redundant.
                await self._subscription.drain_ready()
                return


class _Subscription:
    """`pactl subscribe` as a long-running process; leaving the context kills and reaps the
    process."""

    def __init__(self, pactl: str) -> None:
        self._pactl = pactl
        self._process: asyncio.subprocess.Process | None = None

    async def __aenter__(self) -> Self:
        try:
            self._process = await asyncio.create_subprocess_exec(
                self._pactl,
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
    def returncode(self) -> int | None:
        return None if self._process is None else self._process.returncode

    async def readline(self) -> str | None:
        """Next line without `\\n`; `None` after EOF (exit code known if the process already
        exited).

        A line longer than the stream buffer limit is discarded: the return is an empty string, and
        the watch does not fall over on one event (the rest of the line is not an event either).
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
