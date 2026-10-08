"""Temat `system` (spec §7.16): obciążenie CPU, RAM, temperatura CPU, sieć, dysk i top procesy.

Odczyt co `INTERVAL_S` z `/proc` i `/sys` (`integrations.sysstats`) idzie w wątku. Różnice (CPU,
sieć, procesy) liczone są względem poprzedniej udanej próbki, a historie ostatnich
`HISTORY_POINTS` punktów żyją tylko w pamięci: temat jest ulotny (bez SQLite, bez `restore`).

Błędem tematu jest tylko brak odczytu `/proc/stat` albo `/proc/meminfo` (komunikat ze stałych
`sysstats`). Pozostałe części przy błędzie dają `None` albo pustą listę. Nazwy procesów nigdy nie
trafiają do logów; jedyny log to zmiana wyniku wyszukiwania czujnika.
"""

import asyncio
import os
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import structlog
from pydantic import BaseModel

from deskstation.core.errors import SourceFailure
from deskstation.core.supervisor import PollingSource
from deskstation.core.topics import ErrorKind
from deskstation.integrations import sysstats
from deskstation.integrations.sysstats import (
    CpuTimes,
    DiskUsage,
    MemoryInfo,
    ProcKey,
    ProcSample,
    SysStatsError,
    TempSensor,
)

log = structlog.get_logger(__name__)

INTERVAL_S = 2.0
HISTORY_POINTS = 60
TOP_PROCESSES = 3


class SystemCpu(BaseModel):
    pct: int | None
    history: list[int | None]


class SystemMemory(BaseModel):
    pct: int
    used_bytes: int
    total_bytes: int
    swap_used_bytes: int
    swap_total_bytes: int
    history: list[int]


class SystemTemperature(BaseModel):
    celsius: int | None
    history: list[int | None]


class SystemNetwork(BaseModel):
    down_bytes_per_s: int | None
    up_bytes_per_s: int | None
    down_history: list[int | None]
    up_history: list[int | None]


class SystemDisk(BaseModel):
    path: str
    pct: int
    used_bytes: int
    total_bytes: int


class TopCpuProcess(BaseModel):
    name: str
    cpu_pct: int


class TopMemoryProcess(BaseModel):
    name: str
    memory_bytes: int


class SystemProcesses(BaseModel):
    top_cpu: list[TopCpuProcess]
    top_memory: list[TopMemoryProcess]


class SystemData(BaseModel):
    cpu: SystemCpu
    memory: SystemMemory
    temperature: SystemTemperature | None
    network: SystemNetwork
    disk: SystemDisk | None
    processes: SystemProcesses


@dataclass(frozen=True)
class _Sample:
    """Jeden odczyt z wątku. `searched` mówi, czy w tym odczycie szukano czujnika."""

    at: float
    cpu: CpuTimes
    memory: MemoryInfo
    searched: bool
    sensor: TempSensor | None
    celsius: int | None
    net: dict[str, tuple[int, int]]
    disk: DiskUsage | None
    processes: dict[ProcKey, ProcSample] | None


class SystemSource(PollingSource):
    topic = "system"
    volatile = True

    def __init__(
        self,
        *,
        proc: Path | None = None,
        sysfs: Path | None = None,
        disk_path: Path | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        page_size: int | None = None,
    ) -> None:
        """Ścieżki `None` to stałe `sysstats` czytane przy każdym odczycie.

        Testy podmieniają te stałe. `page_size=None` to `os.sysconf("SC_PAGE_SIZE")`.
        """
        self._proc = proc
        self._sysfs = sysfs
        self._disk_path = disk_path
        self._monotonic = monotonic
        self._page_size = os.sysconf("SC_PAGE_SIZE") if page_size is None else page_size
        self._prev: _Sample | None = None
        # Czujnik do odczytu w następnej próbce; `None` oznacza: szukaj od nowa.
        self._sensor: TempSensor | None = None
        self._logged_sensor: str | None = None
        self._cpu_history: deque[int | None] = deque(maxlen=HISTORY_POINTS)
        self._memory_history: deque[int] = deque(maxlen=HISTORY_POINTS)
        self._temperature_history: deque[int | None] = deque(maxlen=HISTORY_POINTS)
        self._down_history: deque[int | None] = deque(maxlen=HISTORY_POINTS)
        self._up_history: deque[int | None] = deque(maxlen=HISTORY_POINTS)

    def interval(self) -> float:
        return INTERVAL_S

    async def poll(self) -> SystemData:
        try:
            sample = await asyncio.to_thread(self._read, self._sensor)
        except SysStatsError as exc:
            raise SourceFailure(ErrorKind.UNAVAILABLE, str(exc)) from None
        return self._apply(sample)

    def _read(self, known: TempSensor | None) -> _Sample:
        """Cała próbka w wątku; nie zmienia stanu źródła (to robi `_apply` w pętli zdarzeń)."""
        proc = sysstats.PROC if self._proc is None else self._proc
        sysfs = sysstats.SYSFS if self._sysfs is None else self._sysfs
        disk_path = sysstats.DISK_PATH if self._disk_path is None else self._disk_path
        cpu = sysstats.read_cpu_times(proc)
        memory = sysstats.read_memory(proc)
        at = self._monotonic()
        sensor = known
        searched = sensor is None
        if searched:
            sensor = _quietly(lambda: sysstats.find_cpu_sensor(sysfs), None)
        celsius = None if sensor is None else sysstats.read_celsius(sensor)
        net = _quietly(
            lambda: sysstats.read_net_counters(sysfs, sysstats.physical_interfaces(sysfs)), {}
        )
        disk = _quietly(lambda: sysstats.disk_usage(disk_path), None)
        processes = _quietly(lambda: sysstats.read_processes(proc, self._page_size), None)
        return _Sample(at, cpu, memory, searched, sensor, celsius, net, disk, processes)

    def _apply(self, cur: _Sample) -> SystemData:
        prev = self._prev
        self._prev = cur
        if cur.searched:
            description = "none" if cur.sensor is None else cur.sensor.description
            if description != self._logged_sensor:
                log.info("system_sensor", sensor=description)
                self._logged_sensor = description
        # Po odczycie z wynikiem `None` czujnik jest szukany od nowa w następnej próbce.
        self._sensor = cur.sensor if cur.celsius is not None else None

        cpu_pct = None if prev is None else sysstats.cpu_percent(prev.cpu, cur.cpu)
        rates = None if prev is None else sysstats.net_rates(prev.net, cur.net, cur.at - prev.at)
        down, up = (None, None) if rates is None else rates
        top_cpu: list[tuple[str, int]] = []
        if prev is not None and prev.processes is not None and cur.processes is not None:
            total_ticks = cur.cpu.total - prev.cpu.total
            top_cpu = sysstats.top_cpu(prev.processes, cur.processes, total_ticks, TOP_PROCESSES)
        top_memory = (
            [] if cur.processes is None else sysstats.top_memory(cur.processes, TOP_PROCESSES)
        )

        self._cpu_history.append(cpu_pct)
        self._memory_history.append(cur.memory.pct)
        self._temperature_history.append(cur.celsius)
        self._down_history.append(down)
        self._up_history.append(up)

        memory = cur.memory
        return SystemData(
            cpu=SystemCpu(pct=cpu_pct, history=list(self._cpu_history)),
            memory=SystemMemory(
                pct=memory.pct,
                used_bytes=memory.used_bytes,
                total_bytes=memory.total_bytes,
                swap_used_bytes=memory.swap_used_bytes,
                swap_total_bytes=memory.swap_total_bytes,
                history=list(self._memory_history),
            ),
            temperature=(
                None
                if cur.sensor is None
                else SystemTemperature(celsius=cur.celsius, history=list(self._temperature_history))
            ),
            network=SystemNetwork(
                down_bytes_per_s=down,
                up_bytes_per_s=up,
                down_history=list(self._down_history),
                up_history=list(self._up_history),
            ),
            disk=(
                None
                if cur.disk is None
                else SystemDisk(
                    path=cur.disk.path,
                    pct=cur.disk.pct,
                    used_bytes=cur.disk.used_bytes,
                    total_bytes=cur.disk.total_bytes,
                )
            ),
            processes=SystemProcesses(
                top_cpu=[TopCpuProcess(name=name, cpu_pct=pct) for name, pct in top_cpu],
                top_memory=[
                    TopMemoryProcess(name=name, memory_bytes=size) for name, size in top_memory
                ],
            ),
        )


def _quietly[T, D](read: Callable[[], T], default: D) -> T | D:
    """Odczyt części próbki: błąd systemu plików daje wartość domyślną, bez wyjątku i bez logu."""
    try:
        return read()
    except OSError:
        return default
