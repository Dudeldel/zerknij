"""`system` topic (spec §7.16): CPU load, RAM, CPU temperature, network, disk and top processes.

A read every `INTERVAL_S` from the platform's `SystemStats` runs in a thread. Differences (CPU,
network, processes) are computed against the previous successful sample, and the histories of the
last `HISTORY_POINTS` points live only in memory: the topic is volatile (no SQLite, no `restore`).

The only topic error is `StatsError` (CPU times or memory). The other parts yield `None` or an
empty list on error. Process names never reach the logs; the only log is a change in the sensor
search result.

"Round half up" roundings are done on integers wherever possible.
"""

import asyncio
import math
import time
from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import structlog
from pydantic import BaseModel

from zerknij.core.errors import SourceFailure
from zerknij.core.supervisor import PollingSource
from zerknij.core.topics import ErrorKind
from zerknij.platform.stats import (
    CpuTimes,
    ProcKey,
    ProcSample,
    StatsError,
    StatsReading,
    SystemStats,
    percent_half_up,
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
    at: float
    reading: StatsReading


class SystemSource(PollingSource):
    topic = "system"
    volatile = True

    def __init__(
        self, stats: SystemStats, *, monotonic: Callable[[], float] = time.monotonic
    ) -> None:
        self._stats = stats
        self._monotonic = monotonic
        self._prev: _Sample | None = None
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
            sample = await asyncio.to_thread(self._read)
        except StatsError as exc:
            raise SourceFailure(ErrorKind.UNAVAILABLE, str(exc)) from None
        return self._apply(sample)

    def _read(self) -> _Sample:
        at = self._monotonic()
        reading = self._stats.read()
        return _Sample(at, reading)

    def _apply(self, sample: _Sample) -> SystemData:
        prev = None if self._prev is None else self._prev.reading
        elapsed = 0.0 if self._prev is None else sample.at - self._prev.at
        self._prev = sample
        cur = sample.reading
        # A sensor is searched for only while none is known, so a changed description is a new
        # search result.
        description = "none" if cur.sensor is None else cur.sensor
        if description != self._logged_sensor:
            log.info("system_sensor", sensor=description)
            self._logged_sensor = description

        cpu_pct = None if prev is None else cpu_percent(prev.cpu, cur.cpu)
        rates = None if prev is None else net_rates(prev.net, cur.net, elapsed)
        down, up = (None, None) if rates is None else rates
        busiest: list[tuple[str, int]] = []
        if prev is not None:
            total_ticks = cur.cpu.total - prev.cpu.total
            busiest = top_cpu(prev.processes, cur.processes, total_ticks, TOP_PROCESSES)
        largest = top_memory(cur.processes, TOP_PROCESSES)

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
                top_cpu=[TopCpuProcess(name=name, cpu_pct=pct) for name, pct in busiest],
                top_memory=[
                    TopMemoryProcess(name=name, memory_bytes=size) for name, size in largest
                ],
            ),
        )


def cpu_percent(prev: CpuTimes, cur: CpuTimes) -> int | None:
    """Share of busy time between samples (0-100); `None` when `total` did not grow."""
    total = cur.total - prev.total
    if total <= 0:
        return None
    busy = min(max(cur.busy - prev.busy, 0), total)
    return percent_half_up(busy, total)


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
    return [(name, min(100, percent_half_up(ticks, total_ticks))) for name, ticks in ranked[:n]]


def top_memory(cur: Mapping[ProcKey, ProcSample], n: int) -> list[tuple[str, int]]:
    """At most `n` groups (by name) by private memory in bytes."""
    sums: dict[str, int] = defaultdict(int)
    for sample in cur.values():
        sums[sample.name] += sample.memory_bytes
    ranked = sorted(((name, size) for name, size in sums.items() if size > 0), key=_by_size)
    return ranked[: max(0, n)]


def _by_size(item: tuple[str, int]) -> tuple[int, str]:
    return (-item[1], item[0])
