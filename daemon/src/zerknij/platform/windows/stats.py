"""Computer statistics on Windows (the `system` topic) through psutil: `WindowsSystemStats`.

A thin adapter: it reads psutil (injected as `psutil_module`, so tests pass a fake) and hands plain
values to `stats_logic`, which does the conversions. There is no CPU temperature: Windows has no
unprivileged sensor (`MSAcpi_ThermalZoneTemperature` is "Not supported" without admin rights, and
psutil has no `sensors_temperatures` there), so `celsius` and `sensor` stay `None`.

Error messages only from the exception's class name: process names, paths and the exception's own
text never reach exceptions or logs.
"""

import sys

assert sys.platform == "win32"

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psutil

from zerknij.platform.stats import (
    CpuTimes,
    DiskUsage,
    MemoryInfo,
    ProcKey,
    ProcSample,
    StatsError,
    StatsReading,
)
from zerknij.platform.windows import stats_logic

# The drive Windows is installed on, `C:\` unless the machine says otherwise.
DEFAULT_DISK_PATH = Path(f"{os.environ.get('SystemDrive', 'C:')}\\")

PROCESS_ATTRS = ["pid", "name", "create_time", "cpu_times", "memory_info"]
# "System Idle Process": its CPU time is the idle time of every CPU, not a program's work.
IDLE_PROCESS_PID = 0


class WindowsSystemStats:
    def __init__(self, *, psutil_module: Any = psutil, disk_path: Path = DEFAULT_DISK_PATH) -> None:
        self._psutil = psutil_module
        self._disk_path = disk_path

    def read(self) -> StatsReading:
        cpu = self._cpu()
        memory = self._memory()
        return StatsReading(
            cpu=cpu,
            memory=memory,
            celsius=None,
            sensor=None,
            net=_quietly(self._net, {}),
            disk=_quietly(self._disk, None),
            processes=_quietly(self._processes, {}),
        )

    def describe(self) -> str:
        self._cpu()
        self._memory()
        interfaces = sorted(_quietly(self._net, {}))
        return stats_logic.describe(
            interfaces, _quietly(self._disk, None), disk_path=str(self._disk_path)
        )

    def _cpu(self) -> CpuTimes:
        try:
            fields = self._psutil.cpu_times()._asdict()
        except Exception as exc:
            raise _psutil_error(exc) from None
        return stats_logic.cpu_times(fields)

    def _memory(self) -> MemoryInfo:
        try:
            ram = self._psutil.virtual_memory()
            total, used = int(ram.total), int(ram.used)
        except Exception as exc:
            raise _psutil_error(exc) from None
        # A machine without a readable swap still has memory to show.
        swap_total, swap_used = _quietly(self._swap, (0, 0))
        return stats_logic.memory(total, used, swap_total, swap_used)

    def _swap(self) -> tuple[int, int]:
        swap = self._psutil.swap_memory()
        return int(swap.total), int(swap.used)

    def _net(self) -> dict[str, tuple[int, int]]:
        counters = {
            name: (int(pair.bytes_recv), int(pair.bytes_sent))
            for name, pair in self._psutil.net_io_counters(pernic=True).items()
        }
        return stats_logic.network(counters, stats_logic.IGNORED_INTERFACE_PREFIXES)

    def _disk(self) -> DiskUsage:
        path = str(self._disk_path)
        usage = self._psutil.disk_usage(path)
        return stats_logic.disk(path, int(usage.used), int(usage.total))

    def _processes(self) -> dict[ProcKey, ProcSample]:
        """All processes; one that vanished, or is denied is skipped."""
        skipped = (self._psutil.NoSuchProcess, self._psutil.AccessDenied)
        result: dict[ProcKey, ProcSample] = {}
        for process in self._psutil.process_iter(PROCESS_ATTRS):
            try:
                info = process.info
                pid, name = info["pid"], info["name"]
                created, cpu, memory = info["create_time"], info["cpu_times"], info["memory_info"]
            except skipped:
                continue
            # psutil stores `None` for an attribute it was denied.
            if pid == IDLE_PROCESS_PID or None in (name, created, cpu, memory):
                continue
            result[stats_logic.proc_key(pid, created)] = stats_logic.proc_sample(
                name, cpu.user, cpu.system, memory.rss
            )
        return result


def _psutil_error(exc: Exception) -> StatsError:
    return StatsError(f"statystyki: błąd psutil ({type(exc).__name__})")


def _quietly[T, D](read: Callable[[], T], default: D) -> T | D:
    """Reading part of a sample: any error yields the default value, no exception, no log."""
    try:
        return read()
    except Exception:
        return default
