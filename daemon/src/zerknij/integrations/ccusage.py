"""Claude usage statistics from `ccusage` (spec §7.11).

The daemon runs `ccusage claude daily --json` as a subprocess and computes today's and the
month's totals from the result. The `claude` subcommand, because since ccusage 20 plain
`daily` sums all agents (e.g. Codex) and has `period` instead of `date`; `claude daily` counts
only Claude Code, in the shape with `date` (verified on 20.0.1).
`SourceFailure` messages go to the `health` topic, visible also while locked, so they consist
only of constants (service name, exit code, exception class name). The process's output and
stderr go only to the log (stderr) or nowhere (stdout).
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

from zerknij.core.clock import TZ_NAME
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind

log = structlog.get_logger(__name__)

SERVICE = "ccusage"
# Fits within POLL_TIMEOUT_S (30 s), because ccusage runs concurrently with the HTTP request.
CCUSAGE_TIMEOUT_S = 20.0
MAX_OUTPUT_BYTES = 4 * 1024 * 1024
STDERR_LOG_CHARS = 500
# Further stderr is read and discarded so that a full pipe does not block the process.
_STDERR_KEEP_BYTES = 4096
_READ_CHUNK = 64 * 1024
# How long after killing the group we wait for the pipes to close and the process to be reaped.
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
    """Totals for today and from the start of the month of `today` through `today` inclusive.

    All entries must have a valid shape, also those outside the month; the other report fields
    (`inputTokens`, `modelBreakdowns`, `totals` and others) are ignored.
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
    """SIGKILL for the whole group: `ccusage` is often a Node script that spawns further
    processes."""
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
        # First day of the month in the format from the ccusage documentation; the timezone is the
        # same as in the daemon's "today".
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
                    # Together, because too large an output must be caught before the process
                    # finishes.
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
        """Cleans up after a run: kills the group if it did not finish, reaps the process, closes
        the pipes.

        We kill the group regardless of `returncode`: the direct child may have already exited,
        while its child (an npx-style wrapper) still holds stdout and would be orphaned without
        the kill. As long as anyone in the group is alive, the kernel does not release its PGID,
        so the signal cannot hit a foreign process. It also works on cancellation: a repeated
        cancellation does not interrupt the cleanup.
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
        # Reading to EOF closes the pipe transports (otherwise `__del__` raises ResourceWarning);
        # after killing the group EOF comes right away. The limit is for a descendant outside the
        # group (setsid).
        try:
            async with asyncio.timeout(_DRAIN_TIMEOUT_S):
                await asyncio.gather(process.wait(), _drain(process.stdout), _drain(process.stderr))
        except TimeoutError:
            log.warning("ccusage_failed", reason="pipes_not_closed")
