"""Neutral process helpers: a child in its own group, killed together with its descendants, and the
daemon executing its own command line again."""

import asyncio
import sys
from collections.abc import Callable
from types import ModuleType
from typing import Any, NoReturn


def _backend() -> ModuleType:
    if sys.platform.startswith("linux"):
        from zerknij.platform.linux import processes

        return processes
    if sys.platform == "win32":
        from zerknij.platform.windows import processes as windows_processes

        return windows_processes
    raise RuntimeError(f"Nieobsługiwana platforma: {sys.platform}")


def group_spawn_kwargs() -> dict[str, Any]:
    """Keyword arguments for `asyncio.create_subprocess_exec`: the child in its own group."""
    result: dict[str, Any] = _backend().group_spawn_kwargs()
    return result


def kill_group(process: asyncio.subprocess.Process) -> None:
    """Kill the child started with `group_spawn_kwargs()` together with its whole group."""
    _backend().kill_group(process)


def install_stop_handlers(loop: asyncio.AbstractEventLoop, stop: Callable[[], None]) -> None:
    """Call `stop` (on the loop's thread) when the process is asked to end.

    Linux: SIGTERM and SIGINT. Windows: Ctrl+C and Ctrl+Break of a console run.
    """
    _backend().install_stop_handlers(loop, stop)


def can_reexec() -> bool:
    """Whether `reexec()` works here (it replaces the process, keeping its id and parent)."""
    return sys.platform.startswith("linux")


def reexec() -> NoReturn:
    """Replace this process with its own command line again (the same interpreter, arguments and
    environment). Call it only after everything is closed: the new program starts from scratch."""
    _backend().reexec()
    raise AssertionError("reexec returned")  # the backend never returns
