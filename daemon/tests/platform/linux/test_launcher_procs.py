"""`LinuxLauncher` process checks: `is_running` with a fake `pgrep` in tmp_path (the real `pgrep`
is never called) and `process_names` on a fake `/proc` tree.
"""

import asyncio
import os
import time
from pathlib import Path

import pytest

from tests.helpers.fake_proc import add_process
from tests.helpers.wait import wait_until
from zerknij.platform.launcher import ProcessCheckError
from zerknij.platform.linux import launcher
from zerknij.platform.linux.launcher import LinuxLauncher, process_names

pytestmark = pytest.mark.linux_only

FAKE_PGREP = """#!/bin/sh
printf '%s\\n' "$$" > {pid}
for arg in "$@"; do printf '%s\\n' "$arg"; done > {record}
exit {code}
"""

SLEEPING_PGREP = """#!/bin/sh
printf '%s\\n' "$$" > {pid}
exec sleep 30
"""


def install(tmp_path: Path, script: str, **fields: object) -> LinuxLauncher:
    """A launcher whose `pgrep` is the given stand-in."""
    pgrep = tmp_path / "fake-pgrep"
    pgrep.write_text(
        script.format(pid=tmp_path / "pid", record=tmp_path / "args", **fields), encoding="utf-8"
    )
    pgrep.chmod(0o755)
    return LinuxLauncher(pgrep=str(pgrep))


async def test_exit_zero_means_running(tmp_path: Path) -> None:
    launcher_ = install(tmp_path, FAKE_PGREP, code=0)
    assert await launcher_.is_running("Discord") is True


async def test_exit_one_means_not_running(tmp_path: Path) -> None:
    launcher_ = install(tmp_path, FAKE_PGREP, code=1)
    assert await launcher_.is_running("Discord") is False


async def test_other_exit_code_is_an_error(tmp_path: Path) -> None:
    launcher_ = install(tmp_path, FAKE_PGREP, code=2)
    with pytest.raises(ProcessCheckError) as caught:
        await launcher_.is_running("Discord")
    assert caught.value.message == "pgrep: kod wyjścia 2"
    assert str(caught.value) == "pgrep: kod wyjścia 2"


async def test_argv_is_exact_and_limited_to_the_users_processes(tmp_path: Path) -> None:
    launcher_ = install(tmp_path, FAKE_PGREP, code=0)
    await launcher_.is_running("Discord")
    recorded = (tmp_path / "args").read_text(encoding="utf-8").splitlines()
    assert recorded == ["-x", "-u", str(os.getuid()), "--", "Discord"]


async def test_missing_program_is_an_error(tmp_path: Path) -> None:
    launcher_ = LinuxLauncher(pgrep=str(tmp_path / "nie-ma-takiego-pgrep"))
    with pytest.raises(ProcessCheckError) as caught:
        await launcher_.is_running("Discord")
    assert caught.value.message == "pgrep: brak programu"


async def test_timeout_kills_and_reaps_the_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launcher_ = install(tmp_path, SLEEPING_PGREP)
    monkeypatch.setattr(launcher, "PGREP_TIMEOUT_S", 0.3)
    started = time.monotonic()
    with pytest.raises(ProcessCheckError) as caught:
        await launcher_.is_running("Discord")
    assert time.monotonic() - started < 2
    assert caught.value.message == "pgrep: brak odpowiedzi w 0.3 s"
    pid = int((tmp_path / "pid").read_text(encoding="utf-8"))
    # Reaped (not a zombie): the process directory is gone.
    await wait_until(lambda: not Path(f"/proc/{pid}").exists(), timeout=2)


async def test_cancellation_kills_and_reaps_the_process(tmp_path: Path) -> None:
    launcher_ = install(tmp_path, SLEEPING_PGREP)
    task = asyncio.create_task(launcher_.is_running("Discord"))
    await wait_until(
        lambda: (tmp_path / "pid").exists() and bool((tmp_path / "pid").read_text(encoding="utf-8"))
    )
    pid = int((tmp_path / "pid").read_text(encoding="utf-8"))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await wait_until(lambda: not Path(f"/proc/{pid}").exists(), timeout=2)


def test_process_names_reads_comm_of_user_processes(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    proc.mkdir()
    add_process(proc, 10, comm="keepass2")
    add_process(proc, 11, comm="gnome-terminal-")
    (proc / "self").mkdir()  # non-numeric entries are skipped
    (proc / "12").mkdir()  # a process without `comm` (vanished) is skipped
    assert LinuxLauncher(proc=proc).process_names() == {"keepass2", "gnome-terminal-"}
    assert process_names(proc, uid=os.getuid() + 1) == set()
