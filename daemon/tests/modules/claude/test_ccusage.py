"""ccusage (spec §7.11): a fake in tmp_path, the real ccusage never starts."""

import asyncio
import gc
import json
import sys
import time
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import structlog

from tests.helpers.processes import alive, gone, kill_hard, script_argv
from tests.helpers.wait import wait_until
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.modules.claude import ccusage
from zerknij.modules.claude.ccusage import (
    CCUSAGE_TIMEOUT_S,
    MAX_OUTPUT_BYTES,
    CcusageClient,
    ClaudeStats,
    UsageTotals,
    summarize,
)

FIXTURE = Path(__file__).parents[2] / "fixtures" / "ccusage_daily.json"
MARKER = "TAJNY-ZNACZNIK-7f3a"
BAD_SHAPE = "ccusage: nieoczekiwany kształt wyjścia"

# Fake: records argv and PID (and the grandchild PID in "grandchild" mode), then runs the mode.
FAKE_SCRIPT = """#!{python}
import json, os, subprocess, sys, time
mode = {mode!r}
record = {record!r}
entry = {{
    "argv": sys.argv[1:],
    "pid": os.getpid(),
    "home": os.environ.get("HOME"),
    "stdin": sys.stdin.read(),
}}
if mode in ("grandchild", "orphan"):
    grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    entry["grandchild"] = grandchild.pid
with open(record, "a") as handle:
    handle.write(json.dumps(entry) + "\\n")
if mode == "fixture":
    sys.stdout.write(open({fixture!r}).read())
elif mode == "text":
    sys.stdout.write({text!r})
elif mode == "badutf8":
    sys.stdout.buffer.write(b"\\xff\\xfe")
elif mode == "exit":
    sys.stderr.write({marker!r})
    sys.exit({code!r})
elif mode == "big":
    sys.stderr.write({marker!r})
    sys.stdout.write({marker!r} + "x" * {size!r})
    sys.stdout.flush()
    time.sleep(30)
elif mode == "orphan":
    # The parent exits normally while the grandchild (same group) still holds stdout.
    sys.stdout.write('{{"daily": []}}')
    sys.stdout.flush()
elif mode in ("sleep", "grandchild"):
    sys.stdout.write({marker!r})
    sys.stdout.flush()
    time.sleep(30)
"""


class Fake:
    def __init__(self, directory: Path) -> None:
        directory.mkdir()
        self.directory = directory
        self.record = directory / "record.jsonl"
        self.path = directory / "ccusage"

    def write(self, mode: str, *, text: str = "", code: int = 0, size: int = 0) -> list[str]:
        self.path.write_text(
            FAKE_SCRIPT.format(
                python=sys.executable,
                mode=mode,
                record=str(self.record),
                fixture=str(FIXTURE),
                text=text,
                code=code,
                size=size,
                marker=MARKER,
            )
        )
        return script_argv(self.path)

    def entries(self) -> list[dict[str, Any]]:
        if not self.record.exists():
            return []
        return [json.loads(line) for line in self.record.read_text(encoding="utf-8").splitlines()]

    def pids(self) -> list[int]:
        found: list[int] = []
        for entry in self.entries():
            found.append(entry["pid"])
            if "grandchild" in entry:
                found.append(entry["grandchild"])
        return found


@pytest.fixture
def fake(tmp_path: Path) -> Iterator[Fake]:
    instance = Fake(tmp_path / "fake")
    yield instance
    # No fake outlives the test, even when the test (or the code) did not kill it.
    for pid in instance.pids():
        kill_hard(pid)


_alive = alive
_gone = gone


async def _failure(client: CcusageClient, today: date = date(2026, 10, 2)) -> SourceFailure:
    with pytest.raises(SourceFailure) as caught:
        await client.stats(today)
    return caught.value


# --- argv ---------------------------------------------------------------------------------


@pytest.mark.parametrize("today", [date(2026, 10, 1), date(2026, 10, 31)])
def test_argv_since_is_first_day_of_month(today: date) -> None:
    client = CcusageClient(["/opt/ccusage", "--flaga"])
    assert client.argv(today) == [
        "/opt/ccusage",
        "--flaga",
        "claude",
        "daily",
        "--json",
        "--since",
        "20261001",
        "--timezone",
        "Europe/Warsaw",
    ]


def test_defaults() -> None:
    assert CCUSAGE_TIMEOUT_S == 20.0
    assert MAX_OUTPUT_BYTES == 4 * 1024 * 1024
    assert ccusage.SERVICE == "ccusage"


# --- summarize ----------------------------------------------------------------------------


def _report() -> Any:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_summarize_fixture() -> None:
    stats = summarize(_report(), date(2026, 10, 2))
    assert stats == ClaudeStats(
        today=UsageTotals(tokens=300000, cost_usd=1.25),
        month=UsageTotals(tokens=2300000, cost_usd=13.5956),
    )


def test_summarize_skips_dates_outside_month_up_to_today() -> None:
    # 30.09 is before the month, 02.10 is after `today`.
    stats = summarize(_report(), date(2026, 10, 1))
    assert stats.today == UsageTotals(tokens=2000000, cost_usd=12.3456)
    assert stats.month == UsageTotals(tokens=2000000, cost_usd=12.3456)


def test_summarize_no_entry_for_today_gives_zeros_for_today() -> None:
    stats = summarize(_report(), date(2026, 10, 15))
    assert stats.today == UsageTotals(tokens=0, cost_usd=0.0)
    assert stats.month == UsageTotals(tokens=2300000, cost_usd=13.5956)


def test_summarize_empty_daily_gives_zeros() -> None:
    zero = UsageTotals(tokens=0, cost_usd=0.0)
    assert summarize({"daily": []}, date(2026, 10, 2)) == ClaudeStats(today=zero, month=zero)


def test_summarize_rounds_cost_to_four_places() -> None:
    report = {
        "daily": [
            {"date": "2026-10-02", "totalTokens": 1, "totalCost": 0.1},
            {"date": "2026-10-02", "totalTokens": 1, "totalCost": 0.2},
            {"date": "2026-10-01", "totalTokens": 1, "totalCost": 0.123456},
        ]
    }
    stats = summarize(report, date(2026, 10, 2))
    assert stats.today.cost_usd == 0.3
    assert stats.month.cost_usd == 0.4235


def test_summarize_accepts_integer_cost() -> None:
    report = {"daily": [{"date": "2026-10-02", "totalTokens": 5, "totalCost": 3}]}
    assert summarize(report, date(2026, 10, 2)).today == UsageTotals(tokens=5, cost_usd=3.0)


def _entry(**overrides: Any) -> dict[str, Any]:
    base = {"date": "2026-10-02", "totalTokens": 10, "totalCost": 1.5}
    base.update(overrides)
    return base


@pytest.mark.parametrize(
    "report",
    [
        None,
        [],
        "daily",
        42,
        {},
        {"daily": None},
        {"daily": {"2026-10-02": _entry()}},
        {"daily": "tekst"},
        {"daily": [None]},
        {"daily": ["2026-10-02"]},
        {"daily": [[_entry()]]},
        {"daily": [_entry(date="wczoraj")]},
        {"daily": [_entry(date="2026-13-40")]},
        {"daily": [_entry(date=20261002)]},
        {"daily": [_entry(date=None)]},
        {"daily": [{"totalTokens": 1, "totalCost": 1.0}]},
        {"daily": [_entry(totalTokens=-1)]},
        {"daily": [_entry(totalTokens=1.5)]},
        {"daily": [_entry(totalTokens="10")]},
        {"daily": [_entry(totalTokens=True)]},
        {"daily": [_entry(totalTokens=None)]},
        {"daily": [{"date": "2026-10-02", "totalCost": 1.0}]},
        {"daily": [_entry(totalCost="1.5")]},
        {"daily": [_entry(totalCost=True)]},
        {"daily": [_entry(totalCost=None)]},
        {"daily": [_entry(totalCost=float("nan"))]},
        {"daily": [_entry(totalCost=float("inf"))]},
        {"daily": [{"date": "2026-10-02", "totalTokens": 1}]},
        # A malformed entry outside the month is an error too: the report is either valid or not.
        {"daily": [_entry(), _entry(date="2026-08-01", totalTokens=True)]},
    ],
)
def test_summarize_bad_shape(report: Any) -> None:
    with pytest.raises(SourceFailure) as caught:
        summarize(report, date(2026, 10, 2))
    assert caught.value.kind is ErrorKind.INTERNAL
    assert caught.value.message == BAD_SHAPE


def test_summarize_ignores_extra_fields() -> None:
    report = {"daily": [_entry(modelsUsed=7, modelBreakdowns="x", obce={"a": 1})], "totals": 5}
    assert summarize(report, date(2026, 10, 2)).today.tokens == 10


# --- process ------------------------------------------------------------------------------


async def test_stats_runs_fake_and_parses_fixture(fake: Fake) -> None:
    command = fake.write("fixture")
    client = CcusageClient(command)
    stats = await client.stats(date(2026, 10, 2))
    assert stats.today == UsageTotals(tokens=300000, cost_usd=1.25)
    assert stats.month == UsageTotals(tokens=2300000, cost_usd=13.5956)
    [entry] = fake.entries()
    assert entry["argv"] == client.argv(date(2026, 10, 2))[len(command) :]


async def test_stats_inherits_environment_and_closes_stdin(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(fake.directory))
    await CcusageClient(fake.write("fixture")).stats(date(2026, 10, 2))
    [entry] = fake.entries()
    assert entry["home"] == str(fake.directory)
    assert entry["stdin"] == ""


async def test_not_json(fake: Fake) -> None:
    failure = await _failure(CcusageClient(fake.write("text", text="nie json")))
    assert failure.kind is ErrorKind.INTERNAL
    assert failure.message == "ccusage: wyjście nie jest JSON-em"


async def test_invalid_utf8_is_not_json(fake: Fake) -> None:
    failure = await _failure(CcusageClient(fake.write("badutf8")))
    assert failure.kind is ErrorKind.INTERNAL
    assert failure.message == "ccusage: wyjście nie jest JSON-em"


async def test_bad_shape_from_process(fake: Fake) -> None:
    failure = await _failure(CcusageClient(fake.write("text", text='{"daily": 3}')))
    assert failure.kind is ErrorKind.INTERNAL
    assert failure.message == BAD_SHAPE


async def test_exit_code_hides_stderr(fake: Fake) -> None:
    failure = await _failure(CcusageClient(fake.write("exit", code=3)))
    assert failure.kind is ErrorKind.INTERNAL
    assert failure.message == "ccusage: kod wyjścia 3"
    assert MARKER not in failure.message


async def test_stderr_goes_to_log_only(fake: Fake) -> None:
    with structlog.testing.capture_logs() as logs:
        await _failure(CcusageClient(fake.write("exit", code=3)))
    failed = [entry for entry in logs if entry["event"] == "ccusage_failed"]
    assert len(failed) == 1
    assert MARKER in failed[0]["stderr"]
    assert len(failed[0]["stderr"]) <= 500


async def test_stderr_logged_is_truncated(fake: Fake) -> None:
    command = fake.write("exit", code=1)
    fake.path.write_text(fake.path.read_text(encoding="utf-8").replace(MARKER, MARKER + "y" * 5000))
    with structlog.testing.capture_logs() as logs:
        await _failure(CcusageClient(command))
    [failed] = [entry for entry in logs if entry["event"] == "ccusage_failed"]
    assert len(failed["stderr"]) == 500


async def test_missing_command_is_config(tmp_path: Path) -> None:
    failure = await _failure(CcusageClient([str(tmp_path / "nie-ma-takiego")]))
    assert failure.kind is ErrorKind.CONFIG
    assert failure.message == "ccusage: nie można uruchomić (FileNotFoundError)"


@pytest.mark.linux_only  # the exec bit; Windows: test_not_a_program_is_config
async def test_not_executable_is_config(fake: Fake) -> None:
    command = fake.write("fixture")
    fake.path.chmod(0o644)
    failure = await _failure(CcusageClient(command))
    assert failure.kind is ErrorKind.CONFIG
    assert failure.message == "ccusage: nie można uruchomić (PermissionError)"


@pytest.mark.windows_only
async def test_not_a_program_is_config(tmp_path: Path) -> None:
    """A file Windows cannot start (`CreateProcess`: not a valid application) is a config error."""
    path = tmp_path / "ccusage"
    path.write_text("nie program", encoding="utf-8")
    failure = await _failure(CcusageClient([str(path)]))
    assert failure.kind is ErrorKind.CONFIG
    assert failure.message == "ccusage: nie można uruchomić (OSError)"


async def test_timeout_kills_and_reaps(fake: Fake) -> None:
    client = CcusageClient(fake.write("sleep"), timeout_s=0.5)
    started = time.monotonic()
    failure = await _failure(client)
    assert time.monotonic() - started < 2
    assert failure.kind is ErrorKind.INTERNAL
    assert failure.message == "ccusage: przekroczono 0.5 s"
    [pid] = fake.pids()
    await wait_until(lambda: _gone(pid))


async def test_timeout_kills_grandchildren_too(fake: Fake) -> None:
    client = CcusageClient(fake.write("grandchild"), timeout_s=0.5)
    started = time.monotonic()
    failure = await _failure(client)
    # The grandchild holds the stdout pipe: without a group kill `wait` would block for 30 s.
    assert time.monotonic() - started < 3
    assert failure.message == "ccusage: przekroczono 0.5 s"
    pids = fake.pids()
    assert len(pids) == 2
    await wait_until(lambda: not any(_alive(pid) for pid in pids))


@pytest.mark.linux_only  # a process group; on Windows the orphan is out of reach (no groups)
@pytest.mark.filterwarnings("error::ResourceWarning")
@pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")
async def test_timeout_kills_descendant_that_outlives_exited_child(fake: Fake) -> None:
    """The parent exited with code 0 while the grandchild holds stdout: no EOF, so a timeout.

    The grandchild must not be orphaned and the subprocess transport must be closed (otherwise
    `BaseSubprocessTransport.__del__` reports "Event loop is closed").
    """
    client = CcusageClient(fake.write("orphan"), timeout_s=0.5)
    started = time.monotonic()
    failure = await _failure(client)
    assert time.monotonic() - started < 3
    assert failure.message == "ccusage: przekroczono 0.5 s"
    pids = fake.pids()
    assert len(pids) == 2
    await wait_until(lambda: not any(_alive(pid) for pid in pids))
    gc.collect()


async def test_cancel_kills_and_reaps(fake: Fake) -> None:
    client = CcusageClient(fake.write("sleep"), timeout_s=20)
    task = asyncio.create_task(client.stats(date(2026, 10, 2)))
    await wait_until(lambda: bool(fake.pids()))
    [pid] = fake.pids()
    assert _alive(pid)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    if sys.platform == "win32":
        # The recorded pid is the venv launcher's child (`tests/helpers/processes.py`), killed as
        # a descendant; `TerminateProcess` ends a process asynchronously.
        await wait_until(lambda: _gone(pid))
    # Already reaped on return from the cancellation: no waiting for another loop iteration.
    assert _gone(pid)


async def test_cancel_kills_grandchildren_too(fake: Fake) -> None:
    client = CcusageClient(fake.write("grandchild"), timeout_s=20)
    task = asyncio.create_task(client.stats(date(2026, 10, 2)))
    await wait_until(lambda: bool(fake.pids()))
    pids = fake.pids()
    started = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - started < 3
    await wait_until(lambda: not any(_alive(pid) for pid in pids))


async def test_output_over_limit_kills_process(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ccusage, "MAX_OUTPUT_BYTES", 1024)
    client = CcusageClient(fake.write("big", size=2048), timeout_s=5)
    started = time.monotonic()
    failure = await _failure(client)
    assert time.monotonic() - started < 3
    assert failure.kind is ErrorKind.INTERNAL
    assert failure.message == "ccusage: wyjście przekracza limit rozmiaru"
    [pid] = fake.pids()
    await wait_until(lambda: _gone(pid))


async def test_output_exactly_at_limit_is_accepted(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = '{"daily": []}'
    monkeypatch.setattr(ccusage, "MAX_OUTPUT_BYTES", len(body))
    stats = await CcusageClient(fake.write("text", text=body)).stats(date(2026, 10, 2))
    assert stats.month.tokens == 0


@pytest.mark.parametrize("mode", ["exit", "big", "sleep", "text", "missing"])
async def test_marker_never_in_message(
    fake: Fake, monkeypatch: pytest.MonkeyPatch, mode: str, tmp_path: Path
) -> None:
    monkeypatch.setattr(ccusage, "MAX_OUTPUT_BYTES", 1024)
    if mode == "missing":
        command = [str(tmp_path / "brak")]
    else:
        command = fake.write(mode, text=MARKER, code=2, size=2048)
    failure = await _failure(CcusageClient(command, timeout_s=0.5))
    assert MARKER not in failure.message
    assert MARKER not in str(failure)
