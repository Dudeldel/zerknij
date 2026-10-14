"""Neutral process-group helpers: a child in its own group, killed together with its descendants."""

import asyncio
import sys
from types import ModuleType
from typing import Any


def _backend() -> ModuleType:
    if sys.platform.startswith("linux"):
        from zerknij.platform.linux import processes

        return processes
    raise RuntimeError(f"Nieobsługiwana platforma: {sys.platform}")


def group_spawn_kwargs() -> dict[str, Any]:
    """Keyword arguments for `asyncio.create_subprocess_exec`: the child in its own group."""
    result: dict[str, Any] = _backend().group_spawn_kwargs()
    return result


def kill_group(process: asyncio.subprocess.Process) -> None:
    """Kill the child started with `group_spawn_kwargs()` together with its whole group."""
    _backend().kill_group(process)
