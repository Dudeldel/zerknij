"""Computer statistics from `/proc` and `/sys` (the `system` topic): read functions and
`LinuxSystemStats`.

No dependencies (no `psutil`). The tree roots are constructor parameters, so tests read fake
trees. Error messages only from constants: process names and file contents never reach exceptions
or logs.

The temperature sensor is exclusively the CPU package from the `coretemp`, `k10temp` and
`zenpower` chips (or the `x86_pkg_temp` zone). From the other hwmon chips (among them
`dell_smm`, whose read goes through SMM and can briefly halt the system) only the `name` file
is read.

"Round half up" roundings are done on integers wherever possible.
"""

import sys

assert sys.platform == "linux"

import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from zerknij.platform.stats import (
    CpuTimes,
    DiskUsage,
    MemoryInfo,
    ProcKey,
    ProcSample,
    StatsError,
    StatsReading,
    percent_half_up,
)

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


@dataclass(frozen=True)
class TempSensor:
    input_path: Path
    description: str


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
        raise StatsError(CPU_UNREADABLE) from None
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
    raise StatsError(CPU_UNREADABLE)


# --- memory ---


def read_memory(proc: Path) -> MemoryInfo:
    """RAM like "used" in `free` from procps 4 (`MemTotal − MemAvailable`) and swap."""
    try:
        text = _read_text(proc / "meminfo")
    except OSError:
        raise StatsError(MEMORY_UNREADABLE) from None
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
        raise StatsError(MEMORY_UNREADABLE)
    total = total_kb * 1024
    used = max(0, total - values["MemAvailable"] * 1024)
    swap_total = max(0, values.get("SwapTotal", 0)) * 1024
    swap_used = max(0, swap_total - values.get("SwapFree", 0) * 1024)
    return MemoryInfo(
        total_bytes=total,
        used_bytes=used,
        pct=min(100, percent_half_up(used, total)),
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


# --- the capability ---


class LinuxSystemStats:
    def __init__(
        self,
        *,
        proc: Path = Path("/proc"),
        sysfs: Path = Path("/sys"),
        disk_path: Path = Path("/"),
        page_size: int | None = None,
    ) -> None:
        """`page_size=None` is `os.sysconf("SC_PAGE_SIZE")`."""
        self._proc = proc
        self._sysfs = sysfs
        self._disk_path = disk_path
        self._page_size = os.sysconf("SC_PAGE_SIZE") if page_size is None else page_size
        # Sensor to read in the next sample; `None` means: search anew.
        self._sensor: TempSensor | None = None

    def read(self) -> StatsReading:
        cpu = read_cpu_times(self._proc)
        memory = read_memory(self._proc)
        sensor = self._sensor
        if sensor is None:
            sensor = _quietly(lambda: find_cpu_sensor(self._sysfs), None)
        celsius = None if sensor is None else read_celsius(sensor)
        # After a read with a `None` result the sensor is searched for anew in the next sample.
        self._sensor = sensor if celsius is not None else None
        net = _quietly(lambda: read_net_counters(self._sysfs, physical_interfaces(self._sysfs)), {})
        return StatsReading(
            cpu=cpu,
            memory=memory,
            celsius=celsius,
            sensor=None if sensor is None else sensor.description,
            net=net,
            disk=_quietly(lambda: disk_usage(self._disk_path), None),
            processes=_quietly(lambda: read_processes(self._proc, self._page_size), {}),
        )

    def describe(self) -> str:
        read_cpu_times(self._proc)
        read_memory(self._proc)
        sensor = find_cpu_sensor(self._sysfs)
        interfaces = physical_interfaces(self._sysfs)
        disk = disk_usage(self._disk_path)
        return (
            f"temperatura CPU: {sensor.description if sensor else 'brak czujnika'}; "
            f"sieć: {', '.join(interfaces) or 'brak interfejsów fizycznych'}; "
            f"dysk {self._disk_path}: {f'{disk.pct}%' if disk else 'brak danych'}"
        )


def _quietly[T, D](read: Callable[[], T], default: D) -> T | D:
    """Reading part of a sample: a filesystem error yields the default value, no exception, no
    log."""
    try:
        return read()
    except OSError:
        return default
