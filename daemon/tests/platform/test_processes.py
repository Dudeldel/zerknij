"""Neutral process-group helpers (`zerknij.platform.processes`)."""

import asyncio
import os
import sys

import pytest

from tests.helpers.wait import wait_until
from zerknij.platform.processes import can_reexec, group_spawn_kwargs, kill_group, reexec


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


async def test_kill_group_kills_child_and_grandchild() -> None:
    process = await asyncio.create_subprocess_exec(
        "sh",
        "-c",
        "sleep 30 & echo $!; wait",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        **group_spawn_kwargs(),
    )
    try:
        assert process.stdout is not None
        grandchild = int(await process.stdout.readline())
        assert not _gone(grandchild)

        kill_group(process)
        await process.wait()

        assert _gone(process.pid)
        await wait_until(lambda: _gone(grandchild), timeout=2.0)
    finally:
        kill_group(process)
        await process.wait()


async def test_kill_group_after_exit_is_harmless() -> None:
    process = await asyncio.create_subprocess_exec("true", **group_spawn_kwargs())
    await process.wait()
    kill_group(process)


def test_reexec_runs_the_same_command_line(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, list[str]]] = []

    class Executed(Exception):
        pass

    def execv(path: str, argv: list[str]) -> None:
        calls.append((path, argv))
        raise Executed

    monkeypatch.setattr(os, "execv", execv)
    monkeypatch.setattr(sys, "orig_argv", ["/usr/bin/python3", "/venv/bin/zerknij", "run"])
    assert can_reexec()
    with pytest.raises(Executed):
        reexec()
    assert calls == [(sys.executable, ["/usr/bin/python3", "/venv/bin/zerknij", "run"])]
