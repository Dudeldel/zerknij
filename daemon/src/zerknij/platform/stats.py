"""Computer statistics (the `system` topic): one sample of CPU, memory, temperature, network, disk
and processes.

Differences between samples (CPU load, network rates, top processes) are computed by the source;
an implementation only reads raw counters.
"""

from dataclasses import dataclass
from typing import Protocol

ProcKey = tuple[int, int]  # (pid, starttime): a reused pid has a different starttime

PROCESS_NAME_CHARS = 32


class StatsError(Exception):
    """Failure to read CPU times or memory; the message is fixed (no file contents, no process
    names)."""


@dataclass(frozen=True)
class CpuTimes:
    busy: int
    total: int


@dataclass(frozen=True)
class MemoryInfo:
    total_bytes: int
    used_bytes: int
    pct: int
    swap_total_bytes: int
    swap_used_bytes: int


@dataclass(frozen=True)
class DiskUsage:
    path: str
    used_bytes: int
    total_bytes: int
    pct: int


@dataclass(frozen=True)
class ProcSample:
    name: str
    ticks: int
    memory_bytes: int


@dataclass(frozen=True)
class StatsReading:
    """One sample. `sensor` describes the CPU temperature sensor in use (`None`: no sensor), and
    `celsius` is `None` without a sensor or when its read failed. `processes` is empty when they
    cannot be listed."""

    cpu: CpuTimes
    memory: MemoryInfo
    celsius: int | None
    sensor: str | None
    net: dict[str, tuple[int, int]]
    disk: DiskUsage | None
    processes: dict[ProcKey, ProcSample]


class SystemStats(Protocol):
    def read(self) -> StatsReading:
        """One sample; blocking, called in a thread. Raises StatsError (CPU times or memory);
        the other parts are `None` or empty on error."""
        ...

    def describe(self) -> str:
        """The `doctor` detail: temperature sensor, network interfaces and disk. Raises
        StatsError."""
        ...


def percent_half_up(part: int, whole: int) -> int:
    """`part / whole · 100` rounded half up, for `part >= 0` and `whole > 0`."""
    return (200 * part + whole) // (2 * whole)


def safe_process_name(text: str) -> str:
    """A process name for display: non-printable characters as spaces, at most
    `PROCESS_NAME_CHARS` characters, `?` when nothing is left."""
    text = "".join(char if char.isprintable() else " " for char in text)
    return text[:PROCESS_NAME_CHARS].strip() or "?"
