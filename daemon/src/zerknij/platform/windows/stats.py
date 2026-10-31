"""Computer statistics on Windows (the `system` topic): `WindowsSystemStats`.

A thin adapter: it reads psutil (injected as `psutil_module`, so tests pass a fake) and, for the
processes, one `NtQuerySystemInformation` snapshot (`read_process_snapshot`, injected as
`read_processes`), and hands plain values to `stats_logic`, which does the conversions. There is
no CPU temperature: Windows has no unprivileged sensor (`MSAcpi_ThermalZoneTemperature` is "Not
supported" without admin rights, and psutil has no `sensors_temperatures` there), so `celsius`
and `sensor` stay `None`.

Error messages only from the exception's class name: process names, paths and the exception's own
text never reach exceptions or logs.
"""

import sys

assert sys.platform == "win32"

import ctypes
import os
from collections.abc import Callable
from ctypes import wintypes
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

# "System Idle Process": its CPU time is the idle time of every CPU, not a program's work.
IDLE_PROCESS_PID = 0
# The kernel gives System no image name; psutil calls it "System".
SYSTEM_PROCESS_PID = 4
SYSTEM_PROCESS_NAME = "System"

_SYSTEM_PROCESS_INFORMATION = 5
_STATUS_INFO_LENGTH_MISMATCH = -1073741820  # 0xC0000004 as NTSTATUS (signed)
_SNAPSHOT_START_BYTES = 512 * 1024
_SNAPSHOT_ATTEMPTS = 6


def read_process_snapshot() -> list[stats_logic.ProcessRecord]:
    """Every process from one `NtQuerySystemInformation(SystemProcessInformation)` call.

    psutil's per-process calls fall back to such a snapshot for every process it may not open
    (on the Latitude 146 of 297, about 5 ms each, so one read took about 0.6 s and the daemon used
    a quarter to a half of a core); one snapshot gives all of them, protected ones included, with
    no privileges. Raises `OSError` when it fails.
    """
    ntdll = ctypes.WinDLL("ntdll")
    query = ntdll.NtQuerySystemInformation
    query.argtypes = [
        wintypes.ULONG,
        ctypes.c_void_p,
        wintypes.ULONG,
        ctypes.POINTER(wintypes.ULONG),
    ]
    query.restype = wintypes.LONG
    size = _SNAPSHOT_START_BYTES
    for _ in range(_SNAPSHOT_ATTEMPTS):
        buffer = ctypes.create_string_buffer(size)
        returned = wintypes.ULONG()
        status = query(_SYSTEM_PROCESS_INFORMATION, buffer, size, ctypes.byref(returned))
        if status == _STATUS_INFO_LENGTH_MISMATCH:
            # Processes may start between the calls: room to spare.
            size = max(size * 2, returned.value + 64 * 1024)
            continue
        if status < 0:
            raise OSError(f"NtQuerySystemInformation {status & 0xFFFFFFFF:#x}")
        used = returned.value or size
        return stats_logic.parse_process_snapshot(buffer.raw[:used], ctypes.addressof(buffer))
    raise OSError("NtQuerySystemInformation: the process list keeps growing")


class WindowsSystemStats:
    def __init__(
        self,
        *,
        psutil_module: Any = psutil,
        read_processes: Callable[[], list[stats_logic.ProcessRecord]] = read_process_snapshot,
        disk_path: Path = DEFAULT_DISK_PATH,
    ) -> None:
        self._psutil = psutil_module
        self._read_processes = read_processes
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
        """All processes from one snapshot; the idle process and nameless ones are skipped."""
        result: dict[ProcKey, ProcSample] = {}
        for record in self._read_processes():
            name = SYSTEM_PROCESS_NAME if record.pid == SYSTEM_PROCESS_PID else record.name
            if record.pid == IDLE_PROCESS_PID or not name:
                continue
            result[stats_logic.proc_key(record.pid, record.create_time)] = stats_logic.proc_sample(
                name, record.user_s, record.system_s, record.rss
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
