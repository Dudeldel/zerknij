"""Windows statistics from psutil-shaped values: pure conversions, tested on every system.

The adapter (`stats.py`) reads psutil and passes plain values or mappings here, so nothing in this
module imports psutil; the process snapshot's raw buffer is parsed here too
(`parse_process_snapshot`). Results use the neutral types of `zerknij.platform.stats`, with the same
units as the Linux implementation (CPU and process time in hundredths of a second, memory and
network in bytes).
"""

import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from zerknij.platform.stats import (
    CpuTimes,
    DiskUsage,
    MemoryInfo,
    ProcKey,
    ProcSample,
    StatsError,
    percent_half_up,
    safe_process_name,
)

# psutil reports CPU and process times in seconds; the source works in hundredths of a second.
TICKS_PER_SECOND = 100
# Interfaces that are not a physical link: the loopback and the Wi-Fi Direct virtual adapters
# (`Local Area Connection* N`, named in the system language; seen in W9's live check).
IGNORED_INTERFACE_PREFIXES: tuple[str, ...] = (
    "Loopback",
    "Połączenie lokalne*",
    "Local Area Connection*",
)
# `cpu_times()` fields that are part of `system` already (`GetSystemTimes` kernel time includes
# interrupt and DPC time), so they are not added to the total a second time.
_INCLUDED_IN_SYSTEM = frozenset({"interrupt", "dpc"})

MEMORY_UNREADABLE = "Brak odczytu pamięci"
_EXE = ".exe"


def _ticks(seconds: float) -> int:
    return max(0, round(seconds * TICKS_PER_SECOND))


def cpu_times(fields: Mapping[str, float]) -> CpuTimes:
    """`psutil.cpu_times()` fields (seconds, summed over all CPUs): total is every field except
    `interrupt` and `dpc` (included in `system`), busy is the total without `idle`."""
    total = sum(_ticks(value) for name, value in fields.items() if name not in _INCLUDED_IN_SYSTEM)
    idle = _ticks(fields.get("idle", 0.0))
    return CpuTimes(busy=total - idle, total=total)


def memory(total: int, used: int, swap_total: int, swap_used: int) -> MemoryInfo:
    """RAM and swap in bytes; raises StatsError without a total."""
    if total <= 0:
        raise StatsError(MEMORY_UNREADABLE)
    used = max(0, used)
    return MemoryInfo(
        total_bytes=total,
        used_bytes=used,
        pct=min(100, percent_half_up(used, total)),
        swap_total_bytes=max(0, swap_total),
        swap_used_bytes=max(0, swap_used),
    )


def disk(path: str, used: int, total: int) -> DiskUsage:
    pct = 0 if total <= 0 else min(100, percent_half_up(max(0, used), total))
    return DiskUsage(path=path, used_bytes=used, total_bytes=total, pct=pct)


def network(
    counters: Mapping[str, tuple[int, int]], ignored_prefixes: Sequence[str]
) -> dict[str, tuple[int, int]]:
    """`(rx, tx)` per interface, without the ones whose name starts with an ignored prefix
    (case-insensitive)."""
    prefixes = tuple(prefix.casefold() for prefix in ignored_prefixes)
    return {
        name: pair
        for name, pair in counters.items()
        if not (prefixes and name.casefold().startswith(prefixes))
    }


def proc_key(pid: int, create_time: float) -> ProcKey:
    """A reused pid has another creation time, so it is another key."""
    return (pid, int(create_time * 1000))


def proc_sample(name: str, user_s: float, system_s: float, rss: int) -> ProcSample:
    """A process: name without `.exe`, CPU ticks (user plus system) and resident memory."""
    if name.lower().endswith(_EXE):
        name = name[: -len(_EXE)]
    return ProcSample(
        name=safe_process_name(name),
        ticks=_ticks(user_s + system_s),
        memory_bytes=max(0, rss),
    )


def describe(
    interfaces: Sequence[str], disk: DiskUsage | None, *, disk_path: str | None = None
) -> str:
    """The `doctor` detail in the Linux format; Windows has no CPU temperature sensor.

    `disk_path` names the disk when `disk` is `None`.
    """
    path = disk.path if disk is not None else disk_path
    return (
        "temperatura CPU: brak czujnika; "
        f"sieć: {', '.join(interfaces) or 'brak interfejsów fizycznych'}; "
        f"dysk {path}: {f'{disk.pct}%' if disk else 'brak danych'}"
    )


# --- the process snapshot ---
#
# `NtQuerySystemInformation(SystemProcessInformation)` returns one `SYSTEM_PROCESS_INFORMATION`
# record per process, chained by `NextEntryOffset` (0 on the last one); each record is followed by
# its threads, and the image names lie elsewhere in the same buffer. Offsets of the x64 layout:
_NEXT_ENTRY_OFFSET = 0x00
_CREATE_TIME = 0x20  # FILETIME (100 ns since 1601), then UserTime and KernelTime (100 ns)
_IMAGE_NAME = 0x38  # UNICODE_STRING: Length (bytes) u16, MaximumLength u16, padding, Buffer u64
_UNIQUE_PROCESS_ID = 0x50
_WORKING_SET_SIZE = 0x90
# The fields read here end with `WorkingSetSize`.
PROCESS_ENTRY_SIZE = _WORKING_SET_SIZE + 8
_FILETIME_UNIX_EPOCH = 116_444_736_000_000_000
_HUNDRED_NS_PER_SECOND = 10_000_000


@dataclass(frozen=True)
class ProcessRecord:
    """One process of the snapshot, in psutil's units (seconds; `rss` is the working set)."""

    pid: int
    name: str
    create_time: float
    user_s: float
    system_s: float
    rss: int


def _image_name(raw: bytes, base: int, length: int, pointer: int) -> str:
    start = pointer - base
    if length == 0 or start < 0 or start + length > len(raw):
        return ""
    return raw[start : start + length].decode("utf-16-le", errors="replace")


def parse_process_snapshot(raw: bytes, base: int) -> list[ProcessRecord]:
    """Records of a `SystemProcessInformation` buffer that lay at address `base`.

    A record that does not fit, or a next offset past the end, ends the list; a name outside the
    buffer is empty. The idle process and System have no name from the kernel.
    """
    records: list[ProcessRecord] = []
    offset = 0
    while offset + PROCESS_ENTRY_SIZE <= len(raw):
        (next_offset,) = struct.unpack_from("<I", raw, offset + _NEXT_ENTRY_OFFSET)
        create, user, kernel = struct.unpack_from("<qqq", raw, offset + _CREATE_TIME)
        length, _, pointer = struct.unpack_from("<HHxxxxQ", raw, offset + _IMAGE_NAME)
        (pid,) = struct.unpack_from("<Q", raw, offset + _UNIQUE_PROCESS_ID)
        (working_set,) = struct.unpack_from("<Q", raw, offset + _WORKING_SET_SIZE)
        created = (create - _FILETIME_UNIX_EPOCH) / _HUNDRED_NS_PER_SECOND if create else 0.0
        records.append(
            ProcessRecord(
                pid=pid,
                name=_image_name(raw, base, length, pointer),
                create_time=created,
                user_s=user / _HUNDRED_NS_PER_SECOND,
                system_s=kernel / _HUNDRED_NS_PER_SECOND,
                rss=working_set,
            )
        )
        if next_offset == 0:
            break
        offset += next_offset
    return records
