"""`pactl` z limitem czasu: wyciszenie domyślnego mikrofonu i zdarzenia serwera (spec §7.14).

Bez powłoki, stdin na /dev/null, każde wywołanie z `LC_ALL=C` (w polskim locale `pactl` mógłby
tłumaczyć wyjście, a parser czyta angielskie `Mute: yes` i `Event 'change' on source #3`).
Komunikaty `PactlError` trafiają do `health` (widocznego przy blokadzie) i do odpowiedzi akcji,
więc składają się tylko ze stałych i kodu wyjścia; stderr (do 500 znaków) idzie wyłącznie do logu.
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

PACTL = "pactl"  # stała modułu, żeby testy mogły podstawić atrapę
PACTL_TIMEOUT_S = 5.0
PACTL_ENV: dict[str, str] = {"LC_ALL": "C"}
DEFAULT_SOURCE = "@DEFAULT_SOURCE@"
STDERR_LOG_CHARS = 500
# Po `terminate` tyle czekamy na wyjście `pactl subscribe`, potem `kill`.
_TERMINATE_GRACE_S = 1.0
# Po EOF tyle czekamy na kod wyjścia procesu.
_EXIT_CODE_WAIT_S = 1.0

_EVENT_RE = re.compile(r"^Event '[a-z]+' on (source|server) #")
_MUTE_VALUES = {"Mute: yes": True, "Mute: no": False}


class PactlError(Exception):
    """Nie udało się wywołać `pactl`; komunikat zbudowany ze stałych."""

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
        # `communicate` przerwane przez timeout zostawia proces żywy: zabić i zebrać.
        await _kill(process)
        raise PactlError(f"pactl: brak odpowiedzi w {PACTL_TIMEOUT_S:g} s") from exc
    except BaseException:  # anulowanie akcji (limit akcji, zatrzymanie daemona)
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
    """Czy zdarzenie `pactl subscribe` może zmienić wyciszenie albo domyślne źródło."""
    return _EVENT_RE.match(line) is not None


class PactlSubscription:
    """`pactl subscribe` jako proces długotrwały; wyjście z kontekstu zabija i zbiera proces."""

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
            # Także przy drugim anulowaniu w trakcie czekania: proces nie zostaje żywy.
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
        """Następna linia bez `\\n`; `None` po EOF (kod wyjścia znany, jeśli proces już wyszedł).

        Linia dłuższa niż limit bufora strumienia jest odrzucana: zwrot to pusty napis, a źródło
        nie przewraca się na jednym zdarzeniu (pozostała część linii to też nie zdarzenie).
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
        """Linie już leżące w buforze, bez czekania na nowe (EOF zgłosi następny `readline`)."""
        process = self._process
        assert process is not None
        assert process.stdout is not None
        lines: list[str] = []
        while True:
            try:
                # Przy pełnej linii w buforze `readline` nie zawiesza się; inaczej przerywa go
                # `timeout(0)`, a dane zostają w buforze.
                async with asyncio.timeout(0):
                    raw = await process.stdout.readline()
            except TimeoutError:
                break
            except ValueError:
                continue  # linia ponad limit: odrzucona
            if not raw:
                break
            lines.append(_decode(raw))
        return lines
