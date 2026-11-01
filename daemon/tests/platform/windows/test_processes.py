"""Windows process groups (`zerknij.platform.windows.processes`) with real children of
`sys.executable`."""

import asyncio
import subprocess
import sys

import psutil
import pytest

from tests.helpers.wait import wait_until
from zerknij.platform.windows.processes import group_spawn_kwargs, kill_group

pytestmark = pytest.mark.windows_only

_PARENT = (
    "import subprocess, sys\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    "print(child.pid, flush=True)\n"
    "child.wait()\n"
)


def _running(pid: int) -> bool:
    return psutil.pid_exists(pid)


def test_group_spawn_uses_new_process_group() -> None:
    assert group_spawn_kwargs() == {
        "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    }


async def test_kill_group_kills_descendants() -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        _PARENT,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        **group_spawn_kwargs(),
    )
    try:
        assert process.stdout is not None
        child = int(await process.stdout.readline())
        assert _running(child)

        kill_group(process)
        await process.wait()

        assert not _running(process.pid)
        await wait_until(lambda: not _running(child), timeout=5.0)
    finally:
        kill_group(process)
        await process.wait()


async def test_kill_group_after_exit_is_harmless() -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "pass", **group_spawn_kwargs()
    )
    await process.wait()
    kill_group(process)
