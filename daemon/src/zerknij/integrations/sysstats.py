"""Computer statistics from `/proc` and `/sys` (the `system` topic): pure read/compute functions.

No dependencies (no `psutil`). The tree roots are module constants read at call time, so tests
substitute fake trees through `monkeypatch`. Error messages only from constants: process names
and file contents never reach exceptions or logs.

The temperature sensor is exclusively the CPU package from the `coretemp`, `k10temp` and
`zenpower` chips (or the `x86_pkg_temp` zone). From the other hwmon chips (among them
`dell_smm`, whose read goes through SMM and can briefly halt the system) only the `name` file
is read.

"Round half up" roundings are done on integers wherever possible.
"""

import math
import os
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

# Read at call time (`sysstats.PROC`), so tests substitute trees through `monkeypatch`.
PROC = Path("/proc")
SYSFS = Path("/sys")
DISK_PATH = Path("/")

CPU_UNREADABLE = "Brak odczytu /proc/stat"
MEMORY_UNREADABLE = "Brak odczytu /proc/meminfo"

PROCESS_NAME_CHARS = 32
TEMP_MIN_C = -50
TEMP_MAX_C = 150

# Chips with a CPU package temperature, in selection order, with labels in order of preference.
_SENSOR_CHIPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("coretemp", ("Package id 0",)),
    ("k10temp", ("Tdie", "Tctl")),
    ("zenpower", ("Tdie", "Tctl")),
)
_THERMAL_ZONE_TYPE = "x86_pkg_temp"
_TRAILING_NUMBER = re.compile(r"(\d+)$")

ProcKey = tuple[int, int]  # (pid, starttime): a reused pid has a different starttime


class SysStatsError(Exception):
    """Failure to read `/proc/stat` or `/proc/meminfo`; the message is one of the module
    constants."""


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
class TempSensor:
    input_path: Path
    description: str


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


def _percent_half_up(part: int, whole: int) -> int:
    """`part / whole · 100` rounded half up, for `part >= 0` and `whole > 0`."""
    return (200 * part + whole) // (2 * whole)


def _read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8", errors="replace")


def _numeric_order(path: Path) -> tuple[int, str]:
    match = _TRAILING_NUMBER.search(path.name)
    return (int(match.group(1)) if match else -1, path.name)


# --- CPU ---


def read_cpu_times(proc: Path) -> CpuTimes:
    """First `cpu ` line of `<proc>/stat`: busy is user+nice+system+irq+softirq+steal.

    `guest` and `guest_nice` are already included in `user` and `nice`, so they are not added.
    """
    try:
        text = _read_text(proc / "stat")
    except OSError:
        raise SysStatsError(CPU_UNREADABLE) from None
    for line in text.splitlines():
        if not line.startswith("cpu "):
            continue
        try:
            fields = [int(value) for value in line.split()[1:]]
        except ValueError:
            break
        if len(fields) < 4:
            break
        fields += [0] * (8 - len(fields))
        user, nice, system, idle, iowait, irq, softirq, steal = fields[:8]
        busy = user + nice + system + irq + softirq + steal
        return CpuTimes(busy=busy, total=busy + idle + iowait)
    raise SysStatsError(CPU_UNREADABLE)


def cpu_percent(prev: CpuTimes, cur: CpuTimes) -> int | None:
    """Share of busy time between samples (0-100); `None` when `total` did not grow."""
    total = cur.total - prev.total
    if total <= 0:
        return None
    busy = min(max(cur.busy - prev.busy, 0), total)
    return _percent_half_up(busy, total)


# --- memory ---


def read_memory(proc: Path) -> MemoryInfo:
    """RAM like "used" in `free` from procps 4 (`MemTotal − MemAvailable`) and swap."""
    try:
        text = _read_text(proc / "meminfo")
    except OSError:
        raise SysStatsError(MEMORY_UNREADABLE) from None
    values: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts:
            try:
                values[key] = int(parts[0])
            except ValueError:
                continue
    total_kb = values.get("MemTotal", 0)
    if total_kb <= 0 or "MemAvailable" not in values:
        raise SysStatsError(MEMORY_UNREADABLE)
    total = total_kb * 1024
    used = max(0, total - values["MemAvailable"] * 1024)
    swap_total = max(0, values.get("SwapTotal", 0)) * 1024
    swap_used = max(0, swap_total - values.get("SwapFree", 0) * 1024)
    return MemoryInfo(
        total_bytes=total,
        used_bytes=used,
        pct=min(100, _percent_half_up(used, total)),
        swap_total_bytes=swap_total,
        swap_used_bytes=swap_used,
    )


# --- temperature ---


def _hwmon_chips(sysfs: Path) -> list[tuple[Path, str]]:
    """(directory, chip name) for `hwmon*` with a `name` file; reads nothing from other files."""
    chips = []
    try:
        directories = sorted((sysfs / "class" / "hwmon").glob("hwmon*"), key=_numeric_order)
    except OSError:
        return []
    for directory in directories:
        try:
            chips.append((directory, _read_text(directory / "name").strip()))
        except OSError:
            continue
    return chips


def _label_input(directory: Path, label: str) -> Path | None:
    for label_file in sorted(directory.glob("temp*_label"), key=_numeric_order):
        try:
            text = _read_text(label_file).strip()
        except OSError:
            continue
        if text == label:
            input_path = label_file.with_name(label_file.name.removesuffix("_label") + "_input")
            return input_path if input_path.is_file() else None
    return None


def find_cpu_sensor(sysfs: Path) -> TempSensor | None:
    """CPU package temperature: coretemp, k10temp, zenpower, then the `x86_pkg_temp` zone."""
    chips = _hwmon_chips(sysfs)
    for chip_name, labels in _SENSOR_CHIPS:
        for label in labels:
            for directory, name in chips:
                if name != chip_name:
                    continue
                input_path = _label_input(directory, label)
                if input_path is not None:
                    return TempSensor(input_path, f"{chip_name}: {label}")
    try:
        zones = sorted((sysfs / "class" / "thermal").glob("thermal_zone*"), key=_numeric_order)
    except OSError:
        return None
    for zone in zones:
        try:
            zone_type = _read_text(zone / "type").strip()
        except OSError:
            continue
        if zone_type == _THERMAL_ZONE_TYPE:
            return TempSensor(zone / "temp", f"thermal_zone: {_THERMAL_ZONE_TYPE}")
    return None


def read_celsius(sensor: TempSensor) -> int | None:
    """Millidegrees to °C rounded half toward +∞; `None` on error or a result out of range."""
    try:
        millideg = int(_read_text(sensor.input_path).strip())
    except (OSError, ValueError):
        return None
    celsius = (millideg + 500) // 1000
    if not TEMP_MIN_C <= celsius <= TEMP_MAX_C:
        return None
    return celsius


# --- network ---


def physical_interfaces(sysfs: Path) -> list[str]:
    """Interfaces with a `device` entry in `class/net/<if>/` (without `lo`, bridges, `veth`,
    VPN)."""
    try:
        entries = list((sysfs / "class" / "net").iterdir())
    except OSError:
        return []
    return sorted(entry.name for entry in entries if os.path.lexists(entry / "device"))


def read_net_counters(sysfs: Path, ifaces: Sequence[str]) -> dict[str, tuple[int, int]]:
    """(rx, tx) in bytes per interface; an interface with a read error is skipped."""
    counters = {}
    for name in ifaces:
        statistics = sysfs / "class" / "net" / name / "statistics"
        try:
            rx = int(_read_text(statistics / "rx_bytes").strip())
            tx = int(_read_text(statistics / "tx_bytes").strip())
        except (OSError, ValueError):
            continue
        counters[name] = (rx, tx)
    return counters


def net_rates(
    prev: Mapping[str, tuple[int, int]],
    cur: Mapping[str, tuple[int, int]],
    elapsed_s: float,
) -> tuple[int, int] | None:
    """(download, upload) in B/s from interfaces present in both samples; `None` without elapsed
    time.
    """
    if not elapsed_s > 0:
        return None
    rx = tx = 0
    for name, (cur_rx, cur_tx) in cur.items():
        if name not in prev:
            continue
        rx += max(0, cur_rx - prev[name][0])
        tx += max(0, cur_tx - prev[name][1])
    return math.floor(rx / elapsed_s + 0.5), math.floor(tx / elapsed_s + 0.5)


# --- disk ---


def disk_usage_of(path: str, st: os.statvfs_result) -> DiskUsage:
    """Usage like in `df`: the percentage is used over used plus available (ceiling)."""
    used = (st.f_blocks - st.f_bfree) * st.f_frsize
    total = st.f_blocks * st.f_frsize
    denominator = used + st.f_bavail * st.f_frsize
    pct = 0 if denominator <= 0 else (100 * used + denominator - 1) // denominator
    return DiskUsage(path=path, used_bytes=used, total_bytes=total, pct=min(100, max(0, pct)))


def disk_usage(path: Path) -> DiskUsage | None:
    try:
        st = os.statvfs(path)
    except OSError:
        return None
    return disk_usage_of(str(path), st)


# --- processes ---


def _safe_name(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")
    text = "".join(char if char.isprintable() else " " for char in text)
    return text[:PROCESS_NAME_CHARS].strip() or "?"


def _read_process(directory: Path, page_size: int) -> tuple[ProcKey, ProcSample] | None:
    try:
        pid = int(directory.name)
        stat = (directory / "stat").read_bytes()
        statm = _read_text(directory / "statm").split()
        opening = stat.find(b"(")
        closing = stat.rfind(b")")
        if opening < 0 or closing < opening:
            return None
        fields = stat[closing + 2 :].decode("ascii", errors="replace").split()
        ticks = int(fields[11]) + int(fields[12])
        starttime = int(fields[19])
        memory = max(0, int(statm[1]) - int(statm[2])) * page_size
    except (OSError, ValueError, IndexError):
        return None
    return (pid, starttime), ProcSample(_safe_name(stat[opening + 1 : closing]), ticks, memory)


def read_processes(proc: Path, page_size: int) -> dict[ProcKey, ProcSample]:
    """Sample of all processes; a process that vanished or has odd files is skipped.

    An error in listing `<proc>` itself (`OSError`) is not caught here.
    """
    result: dict[ProcKey, ProcSample] = {}
    for directory in proc.iterdir():
        if not (directory.name.isascii() and directory.name.isdigit()):
            continue
        item = _read_process(directory, page_size)
        if item is not None:
            result[item[0]] = item[1]
    return result


def top_cpu(
    prev: Mapping[ProcKey, ProcSample],
    cur: Mapping[ProcKey, ProcSample],
    total_ticks: int,
    n: int,
) -> list[tuple[str, int]]:
    """At most `n` groups (by name) by share of the whole machine's CPU (0-100)."""
    if total_ticks <= 0 or not prev or n <= 0:
        return []
    newest = max(key[1] for key in prev)
    sums: dict[str, int] = defaultdict(int)
    for key, sample in cur.items():
        before = prev.get(key)
        if before is not None:
            delta = max(0, sample.ticks - before.ticks)
        elif key[1] > newest:
            delta = sample.ticks  # process started after the previous sample
        else:
            delta = 0
        sums[sample.name] += delta
    ranked = sorted(((name, ticks) for name, ticks in sums.items() if ticks > 0), key=_by_size)
    return [(name, min(100, _percent_half_up(ticks, total_ticks))) for name, ticks in ranked[:n]]


def top_memory(cur: Mapping[ProcKey, ProcSample], n: int) -> list[tuple[str, int]]:
    """At most `n` groups (by name) by private memory in bytes."""
    sums: dict[str, int] = defaultdict(int)
    for sample in cur.values():
        sums[sample.name] += sample.memory_bytes
    ranked = sorted(((name, size) for name, size in sums.items() if size > 0), key=_by_size)
    return ranked[: max(0, n)]


def _by_size(item: tuple[str, int]) -> tuple[int, str]:
    return (-item[1], item[0])
