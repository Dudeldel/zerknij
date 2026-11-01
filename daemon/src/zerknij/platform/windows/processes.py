"""Process groups: a new console process group per child, descendants killed through psutil."""

import sys

assert sys.platform == "win32"

import asyncio
import contextlib
import signal
import subprocess
from collections.abc import Callable
from typing import Any

import psutil


def group_spawn_kwargs() -> dict[str, Any]:
    """Its own process group, and no console window: the service runs as `pythonw.exe` without
    a console, so a console program it starts (`codex`, `node` for ccusage, `git`) would
    otherwise open a window of its own for its lifetime."""
    return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}


def kill_group(process: asyncio.subprocess.Process) -> None:
    """Kill the descendants of the process, then the process itself.

    Windows has no process group to signal, so the tree is walked (psutil). The descendants are
    collected first, since they lose their parent once it dies.
    """
    if process.returncode is not None:
        return  # reaped: the pid may already belong to another process
    with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
        leader = psutil.Process(process.pid)
        for child in leader.children(recursive=True):
            with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                child.kill()
        leader.kill()
    # Also kill the leader directly (covers a process psutil could not reach); harmless otherwise.
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            process.kill()


def install_stop_handlers(loop: asyncio.AbstractEventLoop, stop: Callable[[], None]) -> None:
    """Ctrl+C (SIGINT) and Ctrl+Break (SIGBREAK) call `stop` on the loop's thread.

    No Windows event loop has `add_signal_handler`, so `signal.signal` runs the handler in the
    main thread and hands `stop` over to the loop. Must be called from the main thread.
    """

    def handler(signum: int, frame: object) -> None:
        loop.call_soon_threadsafe(stop)

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGBREAK, handler)
