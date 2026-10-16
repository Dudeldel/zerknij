"""Topic `system` (D2): `SystemSource` on a fake `SystemStats` with scripted readings."""

import json
from dataclasses import replace
from typing import Any

import pytest
from structlog.testing import capture_logs

from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.modules.system.source import (
    HISTORY_POINTS,
    INTERVAL_S,
    TOP_PROCESSES,
    SystemCpu,
    SystemData,
    SystemDisk,
    SystemMemory,
    SystemNetwork,
    SystemProcesses,
    SystemSource,
    SystemTemperature,
    TopCpuProcess,
    TopMemoryProcess,
    cpu_percent,
    net_rates,
    top_cpu,
)
from zerknij.platform.stats import (
    CpuTimes,
    DiskUsage,
    MemoryInfo,
    ProcKey,
    ProcSample,
    StatsError,
    StatsReading,
)

PAGE = 4096
SECRET_PROCESS = "tajny-proces-xyz"
SENSOR = "coretemp: Package id 0"
MEMORY = MemoryInfo(
    total_bytes=1000 * 1024,
    used_bytes=470 * 1024,
    pct=47,
    swap_total_bytes=200 * 1024,
    swap_used_bytes=50 * 1024,
)
DISK = DiskUsage(path="/", used_bytes=300, total_bytes=1000, pct=30)
PROCESSES: dict[ProcKey, ProcSample] = {
    (100, 10): ProcSample("chrome", 50, 300 * PAGE),
    (200, 5): ProcSample("gnome-shell", 20, 100 * PAGE),
    (300, 20): ProcSample(SECRET_PROCESS, 5, 50 * PAGE),
}
FIRST = StatsReading(
    cpu=CpuTimes(busy=100, total=1000),
    memory=MEMORY,
    celsius=55,
    sensor=SENSOR,
    net={"eth0": (1000, 500)},
    disk=DISK,
    processes=PROCESSES,
)


class FakeMonotonic:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class ScriptedStats:
    """Hands out the readings (or raises the errors) in order, the last one forever."""

    def __init__(self, *script: StatsReading | StatsError) -> None:
        self.script = list(script)

    def read(self) -> StatsReading:
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, StatsError):
            raise item
        return item

    def describe(self) -> str:
        return "opis"


def source_of(
    *script: StatsReading | StatsError, clock: FakeMonotonic | None = None
) -> SystemSource:
    return SystemSource(ScriptedStats(*script), monotonic=clock or FakeMonotonic())


def dump(data: object) -> dict[str, Any]:
    assert isinstance(data, SystemData)
    result = data.model_dump(mode="json")
    assert isinstance(result, dict)
    return result


def test_metadata() -> None:
    source = source_of(FIRST)
    assert source.topic == "system"
    assert source.volatile is True
    assert source.interval() == 2.0 == INTERVAL_S
    assert (HISTORY_POINTS, TOP_PROCESSES) == (60, 3)


async def test_first_poll() -> None:
    data = dump(await source_of(FIRST).poll())
    assert data["cpu"] == {"pct": None, "history": [None]}
    assert data["memory"] == {
        "pct": 47,
        "used_bytes": 470 * 1024,
        "total_bytes": 1000 * 1024,
        "swap_used_bytes": 50 * 1024,
        "swap_total_bytes": 200 * 1024,
        "history": [47],
    }
    assert data["temperature"] == {"celsius": 55, "history": [55]}
    assert data["network"] == {
        "down_bytes_per_s": None,
        "up_bytes_per_s": None,
        "down_history": [None],
        "up_history": [None],
    }
    assert data["disk"] == {"path": "/", "pct": 30, "used_bytes": 300, "total_bytes": 1000}
    assert data["processes"]["top_cpu"] == []
    assert data["processes"]["top_memory"] == [
        {"name": "chrome", "memory_bytes": 300 * PAGE},
        {"name": "gnome-shell", "memory_bytes": 100 * PAGE},
        {"name": SECRET_PROCESS, "memory_bytes": 50 * PAGE},
    ]
    assert list(data) == ["cpu", "memory", "temperature", "network", "disk", "processes"]


async def test_second_poll_uses_differences() -> None:
    after = {
        **PROCESSES,
        (100, 10): ProcSample("chrome", 90, 300 * PAGE),
        (400, 99): ProcSample("krótki", 12, PAGE),  # started after the previous sample
    }
    second = replace(
        FIRST,
        cpu=CpuTimes(busy=150, total=1200),
        net={"eth0": (5000, 1500), "wlan0": (7000, 7000)},  # wlan0 only in the second: skipped
        processes=after,
    )
    clock = FakeMonotonic()
    source = source_of(FIRST, second, clock=clock)
    await source.poll()
    clock.now += 2.0
    data = dump(await source.poll())
    pct = cpu_percent(CpuTimes(busy=100, total=1000), CpuTimes(busy=150, total=1200))
    assert pct == 25
    assert data["cpu"] == {"pct": pct, "history": [None, pct]}
    rates = net_rates({"eth0": (1000, 500)}, {"eth0": (5000, 1500), "wlan0": (7000, 7000)}, 2.0)
    assert rates == (2000, 500)
    assert data["network"] == {
        "down_bytes_per_s": 2000,
        "up_bytes_per_s": 500,
        "down_history": [None, 2000],
        "up_history": [None, 500],
    }
    expected = top_cpu(PROCESSES, after, 200, TOP_PROCESSES)
    assert expected == [("chrome", 20), ("krótki", 6)]
    assert data["processes"]["top_cpu"] == [
        {"name": name, "cpu_pct": cpu_pct} for name, cpu_pct in expected
    ]
    assert data["memory"]["history"] == [47, 47]
    assert data["temperature"]["history"] == [55, 55]


async def test_history_keeps_last_60_points() -> None:
    readings = [
        replace(
            FIRST,
            cpu=CpuTimes(busy=100 + poll * 10, total=1000 + poll * 40),
            memory=replace(MEMORY, pct=poll),
        )
        for poll in range(1, 62)
    ]
    clock = FakeMonotonic()
    source = source_of(*readings, clock=clock)
    for _ in readings:
        clock.now += 2.0
        data = dump(await source.poll())
    assert data["memory"]["history"] == list(range(2, 62))
    for history in (
        data["cpu"]["history"],
        data["memory"]["history"],
        data["temperature"]["history"],
        data["network"]["down_history"],
        data["network"]["up_history"],
    ):
        assert len(history) == HISTORY_POINTS
    assert data["cpu"]["history"][0] == 25  # read 2, not the `None` from the first
    assert data["network"]["down_history"][0] == 0


async def test_sensor_appears_between_polls() -> None:
    without = replace(FIRST, celsius=None, sensor=None)
    source = source_of(without, without, FIRST, FIRST)
    with capture_logs() as logs:
        first = dump(await source.poll())
        second = dump(await source.poll())
        third = dump(await source.poll())
        fourth = dump(await source.poll())
    assert first["temperature"] is None
    assert second["temperature"] is None
    assert third["temperature"] == {"celsius": 55, "history": [None, None, 55]}
    assert fourth["temperature"] == {"celsius": 55, "history": [None, None, 55, 55]}
    sensor_logs = [entry for entry in logs if entry["event"] == "system_sensor"]
    assert [entry["sensor"] for entry in sensor_logs] == ["none", SENSOR]


async def test_sensor_read_failure_and_recovery() -> None:
    source = source_of(FIRST, replace(FIRST, celsius=None), replace(FIRST, celsius=61))
    first = dump(await source.poll())
    assert first["temperature"] == {"celsius": 55, "history": [55]}
    second = dump(await source.poll())
    # A sensor known from the previous read, the read failed.
    assert second["temperature"] == {"celsius": None, "history": [55, None]}
    third = dump(await source.poll())
    assert third["temperature"] == {"celsius": 61, "history": [55, None, 61]}


async def test_counter_reset_gives_zero_rate() -> None:
    clock = FakeMonotonic()
    source = source_of(FIRST, replace(FIRST, net={"eth0": (10, 900)}), clock=clock)
    await source.poll()
    clock.now += 2.0
    data = dump(await source.poll())
    assert data["network"]["down_bytes_per_s"] == 0
    assert data["network"]["up_bytes_per_s"] == 200


async def test_zero_elapsed_time_gives_no_rate() -> None:
    source = source_of(FIRST)
    await source.poll()
    data = dump(await source.poll())  # the clock stands still
    assert data["network"]["down_bytes_per_s"] is None
    assert data["network"]["down_history"] == [None, None]
    assert data["cpu"]["pct"] is None  # CPU times unchanged


async def test_missing_disk_gives_null_disk() -> None:
    data = dump(await source_of(replace(FIRST, disk=None)).poll())
    assert data["disk"] is None


async def test_stats_error_keeps_history() -> None:
    clock = FakeMonotonic()
    source = source_of(
        FIRST,
        replace(FIRST, cpu=CpuTimes(busy=150, total=1200)),
        StatsError("Brak odczytu /proc/stat"),
        replace(FIRST, cpu=CpuTimes(busy=250, total=1400)),
        clock=clock,
    )
    await source.poll()
    clock.now += 2.0
    before = dump(await source.poll())
    with pytest.raises(SourceFailure) as failure:
        await source.poll()
    assert failure.value.kind == ErrorKind.UNAVAILABLE
    assert failure.value.message == "Brak odczytu /proc/stat"
    clock.now += 4.0
    after = dump(await source.poll())
    assert len(after["cpu"]["history"]) == len(before["cpu"]["history"]) + 1
    # The difference against the last successful sample (before the error).
    assert after["cpu"]["history"] == [None, 25, 50]
    assert after["memory"]["history"] == [47, 47, 47]


async def test_first_read_error_is_unavailable() -> None:
    with pytest.raises(SourceFailure) as failure:
        await source_of(StatsError("Brak odczytu /proc/meminfo")).poll()
    assert failure.value.kind == ErrorKind.UNAVAILABLE
    assert failure.value.message == "Brak odczytu /proc/meminfo"


async def test_no_processes_give_empty_lists() -> None:
    source = source_of(
        FIRST,
        replace(FIRST, cpu=CpuTimes(busy=150, total=1200), processes={}),
        replace(FIRST, cpu=CpuTimes(busy=200, total=1300)),
    )
    await source.poll()
    data = dump(await source.poll())
    assert data["processes"] == {"top_cpu": [], "top_memory": []}
    assert data["cpu"]["pct"] == 25
    data = dump(await source.poll())
    assert data["processes"]["top_cpu"] == []  # no previous sample of processes
    assert data["processes"]["top_memory"]


async def test_process_names_never_reach_logs() -> None:
    busy = {**PROCESSES, (300, 20): ProcSample(SECRET_PROCESS, 500, 50 * PAGE)}
    clock = FakeMonotonic()
    source = source_of(
        FIRST,
        replace(FIRST, cpu=CpuTimes(busy=600, total=1600), processes=busy),
        StatsError("Brak odczytu /proc/stat"),
        replace(FIRST, cpu=CpuTimes(busy=700, total=1800), celsius=None, sensor=None),
        clock=clock,
    )
    with capture_logs() as logs:
        await source.poll()
        clock.now += 2.0
        data = dump(await source.poll())
        with pytest.raises(SourceFailure):
            await source.poll()
        clock.now += 2.0
        await source.poll()
    assert data["processes"]["top_cpu"][0]["name"] == SECRET_PROCESS
    assert logs  # a sensor change is logged
    assert SECRET_PROCESS not in repr(logs)


def test_worst_case_fits_in_16_kb() -> None:
    big = 2147483647
    history = [big] * HISTORY_POINTS
    name = "ż" * 32
    data = SystemData(
        cpu=SystemCpu(pct=big, history=history),
        memory=SystemMemory(
            pct=big,
            used_bytes=big,
            total_bytes=big,
            swap_used_bytes=big,
            swap_total_bytes=big,
            history=history,
        ),
        temperature=SystemTemperature(celsius=big, history=history),
        network=SystemNetwork(
            down_bytes_per_s=big, up_bytes_per_s=big, down_history=history, up_history=history
        ),
        disk=SystemDisk(path="/" + "d" * 254, pct=big, used_bytes=big, total_bytes=big),
        processes=SystemProcesses(
            top_cpu=[TopCpuProcess(name=name, cpu_pct=big)] * TOP_PROCESSES,
            top_memory=[TopMemoryProcess(name=name, memory_bytes=big)] * TOP_PROCESSES,
        ),
    )
    assert len(json.dumps(data.model_dump(mode="json")).encode()) < 16384
