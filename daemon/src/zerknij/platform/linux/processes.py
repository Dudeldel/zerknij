"""Process groups: a new session per child (pgid equal to pid), SIGKILL for the whole group."""

import sys

assert sys.platform == "linux"

import asyncio
import contextlib
import os
import signal
from typing import Any


def group_spawn_kwargs() -> dict[str, Any]:
    return {"start_new_session": True}


def kill_group(process: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    # Also signal the leader directly (covers a group that could not be signalled);
    # harmless otherwise.
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
