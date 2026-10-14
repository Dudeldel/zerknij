"""Neutral process-group helpers (`zerknij.platform.processes`)."""

import asyncio
import os

from tests.helpers.wait import wait_until
from zerknij.platform.processes import group_spawn_kwargs, kill_group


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
