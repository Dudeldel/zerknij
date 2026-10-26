"""Process groups: a new session per child (pgid equal to pid), SIGKILL for the whole group."""

import asyncio
import contextlib
import os
import signal
import sys
from typing import Any, NoReturn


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


def reexec() -> NoReturn:
    # `orig_argv`: the interpreter's own arguments too (`python -m zerknij run`, a console script).
    # Streams first: `exec` drops what is still buffered.
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, sys.orig_argv)
