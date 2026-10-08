"""`procs.is_running`: atrapa `pgrep` w tmp_path (prawdziwy `pgrep` nie jest wołany)."""

import asyncio
import os
import time
from pathlib import Path

import pytest

from deskstation.integrations import procs
from deskstation.integrations.procs import ProcessCheckError, is_running
from tests.helpers.wait import wait_until

FAKE_PGREP = """#!/bin/sh
printf '%s\\n' "$$" > {pid}
for arg in "$@"; do printf '%s\\n' "$arg"; done > {record}
exit {code}
"""

SLEEPING_PGREP = """#!/bin/sh
printf '%s\\n' "$$" > {pid}
exec sleep 30
"""


def install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str, **fields: object) -> Path:
    pgrep = tmp_path / "fake-pgrep"
    pgrep.write_text(
        script.format(pid=tmp_path / "pid", record=tmp_path / "args", **fields), encoding="utf-8"
    )
    pgrep.chmod(0o755)
    monkeypatch.setattr(procs, "PGREP", str(pgrep))
    return pgrep


async def test_exit_zero_means_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install(tmp_path, monkeypatch, FAKE_PGREP, code=0)
    assert await is_running("Discord") is True


async def test_exit_one_means_not_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install(tmp_path, monkeypatch, FAKE_PGREP, code=1)
    assert await is_running("Discord") is False


async def test_other_exit_code_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install(tmp_path, monkeypatch, FAKE_PGREP, code=2)
    with pytest.raises(ProcessCheckError) as caught:
        await is_running("Discord")
    assert caught.value.message == "pgrep: kod wyjścia 2"
    assert str(caught.value) == "pgrep: kod wyjścia 2"


async def test_argv_is_exact_and_limited_to_the_users_processes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(tmp_path, monkeypatch, FAKE_PGREP, code=0)
    await is_running("Discord")
    recorded = (tmp_path / "args").read_text(encoding="utf-8").splitlines()
    assert recorded == ["-x", "-u", str(os.getuid()), "--", "Discord"]


async def test_missing_program_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(procs, "PGREP", str(tmp_path / "nie-ma-takiego-pgrep"))
    with pytest.raises(ProcessCheckError) as caught:
        await is_running("Discord")
    assert caught.value.message == "pgrep: brak programu"


async def test_timeout_kills_and_reaps_the_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(tmp_path, monkeypatch, SLEEPING_PGREP)
    monkeypatch.setattr(procs, "PGREP_TIMEOUT_S", 0.3)
    started = time.monotonic()
    with pytest.raises(ProcessCheckError) as caught:
        await is_running("Discord")
    assert time.monotonic() - started < 2
    assert caught.value.message == "pgrep: brak odpowiedzi w 0.3 s"
    pid = int((tmp_path / "pid").read_text(encoding="utf-8"))
    # Zebrany (nie zombie): katalog procesu zniknął.
    await wait_until(lambda: not Path(f"/proc/{pid}").exists(), timeout=2)


async def test_cancellation_kills_and_reaps_the_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(tmp_path, monkeypatch, SLEEPING_PGREP)
    task = asyncio.create_task(is_running("Discord"))
    await wait_until(lambda: (tmp_path / "pid").exists() and bool((tmp_path / "pid").read_text()))
    pid = int((tmp_path / "pid").read_text(encoding="utf-8"))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await wait_until(lambda: not Path(f"/proc/{pid}").exists(), timeout=2)
