"""Statystyki zużycia Claude'a z `ccusage` (spec §7.11).

Daemon uruchamia `ccusage claude daily --json` jako podproces i liczy z wyniku sumy za dziś
i za miesiąc. Podpolecenie `claude`, bo od ccusage 20 samo `daily` sumuje wszystkie agenty
(np. Codex) i ma `period` zamiast `date`; `claude daily` liczy tylko Claude Code, w kształcie
z `date` (sprawdzone na 20.0.1).
Komunikaty `SourceFailure` trafiają do tematu `health`, widocznego także przy blokadzie, więc
składają się tylko ze stałych (nazwa usługi, kod wyjścia, nazwa klasy wyjątku). Wyjście i stderr
procesu idą wyłącznie do logu (stderr) albo nigdzie (stdout).
"""

import asyncio
import contextlib
import json
import math
import os
import re
import signal
from collections.abc import Sequence
from datetime import date
from typing import Any

import structlog
from pydantic import BaseModel

from deskstation.core.clock import TZ_NAME
from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind

log = structlog.get_logger(__name__)

SERVICE = "ccusage"
# Mieści się w POLL_TIMEOUT_S (30 s), bo ccusage działa współbieżnie z zapytaniem HTTP.
CCUSAGE_TIMEOUT_S = 20.0
MAX_OUTPUT_BYTES = 4 * 1024 * 1024
STDERR_LOG_CHARS = 500
# Dalszy stderr jest czytany i odrzucany, żeby pełny potok nie zablokował procesu.
_STDERR_KEEP_BYTES = 4096
_READ_CHUNK = 64 * 1024
# Ile po zabiciu grupy czekamy na zamknięcie potoków i zebranie procesu.
_DRAIN_TIMEOUT_S = 2.0
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class UsageTotals(BaseModel):
    tokens: int
    cost_usd: float


class ClaudeStats(BaseModel):
    today: UsageTotals
    month: UsageTotals


def _bad_shape() -> SourceFailure:
    return SourceFailure(ErrorKind.INTERNAL, f"{SERVICE}: nieoczekiwany kształt wyjścia")


def _parse_entry(entry: Any) -> tuple[date, int, float]:
    if not isinstance(entry, dict):
        raise _bad_shape()
    raw_date = entry.get("date")
    tokens = entry.get("totalTokens")
    cost = entry.get("totalCost")
    if not isinstance(raw_date, str) or _DATE_RE.fullmatch(raw_date) is None:
        raise _bad_shape()
    try:
        day = date.fromisoformat(raw_date)
    except ValueError:
        raise _bad_shape() from None
    if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0:
        raise _bad_shape()
    if isinstance(cost, bool) or not isinstance(cost, int | float) or not math.isfinite(cost):
        raise _bad_shape()
    return day, tokens, float(cost)


def summarize(report: Any, today: date) -> ClaudeStats:
    """Sumy za dziś i od początku miesiąca `today` do `today` włącznie.

    Wszystkie wpisy muszą mieć poprawny kształt, także te spoza miesiąca; pozostałe pola raportu
    (`inputTokens`, `modelBreakdowns`, `totals` i inne) są ignorowane.
    """
    if not isinstance(report, dict) or not isinstance(report.get("daily"), list):
        raise _bad_shape()
    first = today.replace(day=1)
    today_tokens = month_tokens = 0
    today_cost = month_cost = 0.0
    for entry in report["daily"]:
        day, tokens, cost = _parse_entry(entry)
        if first <= day <= today:
            month_tokens += tokens
            month_cost += cost
        if day == today:
            today_tokens += tokens
            today_cost += cost
    return ClaudeStats(
        today=UsageTotals(tokens=today_tokens, cost_usd=round(today_cost, 4)),
        month=UsageTotals(tokens=month_tokens, cost_usd=round(month_cost, 4)),
    )


class _OutputTooLarge(Exception):
    pass


async def _read_stdout(stream: asyncio.StreamReader) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while chunk := await stream.read(_READ_CHUNK):
        total += len(chunk)
        if total > MAX_OUTPUT_BYTES:
            raise _OutputTooLarge
        chunks.append(chunk)
    return b"".join(chunks)


async def _read_stderr(stream: asyncio.StreamReader) -> bytes:
    kept = b""
    while chunk := await stream.read(_READ_CHUNK):
        if len(kept) < _STDERR_KEEP_BYTES:
            kept += chunk[: _STDERR_KEEP_BYTES - len(kept)]
    return kept


async def _drain(stream: asyncio.StreamReader) -> None:
    while await stream.read(_READ_CHUNK):
        pass


def _kill_group(process: asyncio.subprocess.Process) -> None:
    """SIGKILL dla całej grupy: `ccusage` bywa skryptem Node'a, który odpala dalsze procesy."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()


class CcusageClient:
    def __init__(self, command: Sequence[str], *, timeout_s: float = CCUSAGE_TIMEOUT_S) -> None:
        self._command = list(command)
        self._timeout_s = timeout_s

    def argv(self, today: date) -> list[str]:
        # Pierwszy dzień miesiąca w formacie z dokumentacji ccusage; strefa jak w „dziś” daemona.
        since = today.replace(day=1).strftime("%Y%m%d")
        return [
            *self._command,
            "claude",
            "daily",
            "--json",
            "--since",
            since,
            "--timezone",
            TZ_NAME,
        ]

    async def stats(self, today: date) -> ClaudeStats:
        stdout = await self._run(self.argv(today))
        try:
            report = json.loads(stdout)
        except (ValueError, RecursionError):
            raise SourceFailure(
                ErrorKind.INTERNAL, f"{SERVICE}: wyjście nie jest JSON-em"
            ) from None
        return summarize(report, today)

    async def _run(self, argv: list[str]) -> bytes:
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as exc:
            log.warning("ccusage_failed", reason="spawn", error=type(exc).__name__)
            raise SourceFailure(
                ErrorKind.CONFIG, f"{SERVICE}: nie można uruchomić ({type(exc).__name__})"
            ) from exc
        assert process.stdout is not None and process.stderr is not None
        wait_task = asyncio.ensure_future(process.wait())
        stdout_task = asyncio.ensure_future(_read_stdout(process.stdout))
        stderr_task = asyncio.ensure_future(_read_stderr(process.stderr))
        finished = False
        try:
            try:
                async with asyncio.timeout(self._timeout_s):
                    # Razem, bo za duże wyjście trzeba wychwycić, zanim proces się skończy.
                    _, stdout, stderr = await asyncio.gather(wait_task, stdout_task, stderr_task)
                finished = True
            except TimeoutError:
                log.warning("ccusage_failed", reason="timeout")
                raise SourceFailure(
                    ErrorKind.INTERNAL, f"{SERVICE}: przekroczono {self._timeout_s:g} s"
                ) from None
            except _OutputTooLarge:
                log.warning("ccusage_failed", reason="output_too_large")
                raise SourceFailure(
                    ErrorKind.INTERNAL, f"{SERVICE}: wyjście przekracza limit rozmiaru"
                ) from None
        finally:
            await self._reap(process, wait_task, stdout_task, stderr_task, finished=finished)
        if process.returncode != 0:
            log.warning(
                "ccusage_failed",
                reason="exit_code",
                code=process.returncode,
                stderr=stderr.decode("utf-8", "replace")[:STDERR_LOG_CHARS],
            )
            raise SourceFailure(ErrorKind.INTERNAL, f"{SERVICE}: kod wyjścia {process.returncode}")
        return stdout

    @staticmethod
    async def _reap(
        process: asyncio.subprocess.Process,
        wait_task: "asyncio.Future[int]",
        stdout_task: "asyncio.Future[bytes]",
        stderr_task: "asyncio.Future[bytes]",
        *,
        finished: bool,
    ) -> None:
        """Sprząta po przebiegu: zabija grupę, gdy się nie skończył, zbiera proces, zamyka potoki.

        Grupę zabijamy niezależnie od `returncode`: bezpośredni potomek mógł się już zakończyć, a
        jego potomek (opakowanie w stylu npx) dalej trzyma stdout i bez zabicia zostałby sierotą.
        Dopóki ktoś z grupy żyje, jądro nie oddaje jej PGID, więc sygnał nie trafi w obcy proces.
        Działa też przy anulowaniu: powtórne anulowanie nie przerywa sprzątania.
        """
        cleanup = asyncio.ensure_future(
            CcusageClient._cleanup(process, wait_task, stdout_task, stderr_task, finished)
        )
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            await cleanup
            raise

    @staticmethod
    async def _cleanup(
        process: asyncio.subprocess.Process,
        wait_task: "asyncio.Future[int]",
        stdout_task: "asyncio.Future[bytes]",
        stderr_task: "asyncio.Future[bytes]",
        finished: bool,
    ) -> None:
        tasks = (wait_task, stdout_task, stderr_task)
        for task in tasks:
            task.cancel()
        if not finished:
            _kill_group(process)
        await asyncio.gather(*tasks, return_exceptions=True)
        assert process.stdout is not None and process.stderr is not None
        # Czytanie do EOF zamyka transporty potoków (inaczej `__del__` zgłasza ResourceWarning);
        # po zabiciu grupy EOF przychodzi od razu. Limit na wypadek potomka poza grupą (setsid).
        try:
            async with asyncio.timeout(_DRAIN_TIMEOUT_S):
                await asyncio.gather(process.wait(), _drain(process.stdout), _drain(process.stderr))
        except TimeoutError:
            log.warning("ccusage_failed", reason="pipes_not_closed")
