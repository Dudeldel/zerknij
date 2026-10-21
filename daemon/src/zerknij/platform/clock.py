"""Neutral boot-relative monotonic clock."""

import sys
from types import ModuleType


def _backend() -> ModuleType:
    if sys.platform.startswith("linux"):
        from zerknij.platform.linux import clock

        return clock
    if sys.platform == "win32":
        from zerknij.platform.windows import clock

        return clock
    raise RuntimeError(f"Nieobsługiwana platforma: {sys.platform}")


def boot_monotonic() -> float:
    """Seconds on a monotonic clock that keeps counting while the system sleeps."""
    result: float = _backend().boot_monotonic()
    return result
