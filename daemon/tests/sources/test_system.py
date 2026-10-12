"""Topic `system` (D2): `SystemSource` on fake `/proc` and `/sys` trees."""

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from structlog.testing import capture_logs

from tests.helpers.fake_sysstats import (
    add_hwmon,
    add_net,
    add_stat_process,
    write_cpu,
    write_meminfo,
)
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.integrations import sysstats
from zerknij.integrations.sysstats import (
    CPU_UNREADABLE,
    CpuTimes,
    cpu_percent,
    net_rates,
    read_processes,
    top_cpu,
)
from zerknij.sources.system import (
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
)

PAGE = 4096
SECRET_PROCESS = "tajny-proces-xyz"


class FakeMonotonic:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class Tree:
    proc: Path
    sysfs: Path
    disk: Path
    clock: FakeMonotonic

    def source(self, *, disk: Path | None = None) -> SystemSource:
        return SystemSource(
            proc=self.proc,
            sysfs=self.sysfs,
            disk_path=self.disk if disk is None else disk,
            monotonic=self.clock,
            page_size=PAGE,
        )

    def process(self, pid: int, comm: str, *, utime: int, starttime: int, rss: int = 0) -> None:
        """A process with `rss` pages of private memory; an existing directory is replaced."""
        shutil.rmtree(self.proc / str(pid), ignore_errors=True)
        add_stat_process(
            self.proc,
            pid,
            comm,
            utime=utime,
            starttime=starttime,
            resident_pages=rss + 10,
            shared_pages=10,
        )


@pytest.fixture
def tree(tmp_path: Path) -> Tree:
    proc = tmp_path / "proc"
    sysfs = tmp_path / "sys"
    disk = tmp_path / "disk"
    disk.mkdir()
    for name in ("hwmon", "thermal", "net"):
        (sysfs / "class" / name).mkdir(parents=True)
    write_cpu(proc, user=100, idle=900)
    write_meminfo(proc, total_kb=1000, available_kb=530, swap_total_kb=200, swap_free_kb=150)
    add_hwmon(sysfs, 0, "acpitz", {"temp1": 40000})
    add_hwmon(sysfs, 1, "coretemp", {"Core 0": 50000, "Package id 0": 55000})
    add_net(sysfs, "eth0", rx=1000, tx=500)
    add_net(sysfs, "veth1", rx=10**9, tx=10**9, physical=False)
    built = Tree(proc, sysfs, disk, FakeMonotonic())
    built.process(100, "chrome", utime=50, starttime=10, rss=300)
    built.process(200, "gnome-shell", utime=20, starttime=5, rss=100)
    built.process(300, SECRET_PROCESS, utime=5, starttime=20, rss=50)
    return built


def dump(data: object) -> dict[str, Any]:
    assert isinstance(data, SystemData)
    result = data.model_dump(mode="json")
    assert isinstance(result, dict)
    return result


def test_metadata() -> None:
    source = SystemSource()
    assert source.topic == "system"
    assert source.volatile is True
    assert source.interval() == 2.0 == INTERVAL_S
    assert (HISTORY_POINTS, TOP_PROCESSES) == (60, 3)


async def test_first_poll(tree: Tree) -> None:
    data = dump(await tree.source().poll())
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
    expected_disk = sysstats.disk_usage(tree.disk)
    assert expected_disk is not None
    assert data["disk"]["path"] == str(tree.disk)
    assert data["disk"]["total_bytes"] == expected_disk.total_bytes
    assert 0 <= data["disk"]["pct"] <= 100
    assert data["processes"]["top_cpu"] == []
    assert data["processes"]["top_memory"] == [
        {"name": "chrome", "memory_bytes": 300 * PAGE},
        {"name": "gnome-shell", "memory_bytes": 100 * PAGE},
        {"name": SECRET_PROCESS, "memory_bytes": 50 * PAGE},
    ]
    assert list(data) == ["cpu", "memory", "temperature", "network", "disk", "processes"]


async def test_second_poll_uses_differences(tree: Tree) -> None:
    source = tree.source()
    before = read_processes(tree.proc, PAGE)
    await source.poll()
    write_cpu(tree.proc, user=150, idle=1050)
    add_net(tree.sysfs, "wlan0", rx=7000, tx=7000)  # only in the second sample: skipped
    shutil.rmtree(tree.sysfs / "class" / "net" / "eth0")
    add_net(tree.sysfs, "eth0", rx=5000, tx=1500)
    tree.process(100, "chrome", utime=90, starttime=10, rss=300)
    tree.process(400, "krótki", utime=12, starttime=99, rss=1)  # started after the previous sample
    tree.clock.now += 2.0
    after = read_processes(tree.proc, PAGE)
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
    expected = top_cpu(before, after, 200, TOP_PROCESSES)
    assert expected == [("chrome", 20), ("krótki", 6)]
    assert data["processes"]["top_cpu"] == [
        {"name": name, "cpu_pct": cpu_pct} for name, cpu_pct in expected
    ]
    assert data["memory"]["history"] == [47, 47]
    assert data["temperature"]["history"] == [55, 55]


async def test_history_keeps_last_60_points(tree: Tree) -> None:
    source = tree.source()
    for poll in range(1, 62):
        write_meminfo(tree.proc, total_kb=100, available_kb=100 - poll)
        write_cpu(tree.proc, user=100 + poll * 10, idle=900 + poll * 30)
        tree.clock.now += 2.0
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


async def test_sensor_appears_between_polls(tree: Tree) -> None:
    shutil.rmtree(tree.sysfs / "class" / "hwmon")
    (tree.sysfs / "class" / "hwmon").mkdir()
    source = tree.source()
    with capture_logs() as logs:
        first = dump(await source.poll())
        second = dump(await source.poll())
        add_hwmon(tree.sysfs, 3, "coretemp", {"Package id 0": 55000})
        third = dump(await source.poll())
        fourth = dump(await source.poll())
    assert first["temperature"] is None
    assert second["temperature"] is None
    assert third["temperature"] == {"celsius": 55, "history": [None, None, 55]}
    assert fourth["temperature"] == {"celsius": 55, "history": [None, None, 55, 55]}
    sensor_logs = [entry for entry in logs if entry["event"] == "system_sensor"]
    assert [entry["sensor"] for entry in sensor_logs] == ["none", "coretemp: Package id 0"]


async def test_sensor_read_failure_and_recovery(tree: Tree) -> None:
    source = tree.source()
    first = dump(await source.poll())
    assert first["temperature"] == {"celsius": 55, "history": [55]}
    package_input = tree.sysfs / "class" / "hwmon" / "hwmon1" / "temp2_input"
    package_input.unlink()
    second = dump(await source.poll())
    # A sensor known from the previous read, the read failed.
    assert second["temperature"] == {"celsius": None, "history": [55, None]}
    package_input.write_text("61000\n", encoding="utf-8")
    third = dump(await source.poll())
    assert third["temperature"] == {"celsius": 61, "history": [55, None, 61]}


async def test_counter_reset_gives_zero_rate(tree: Tree) -> None:
    source = tree.source()
    await source.poll()
    shutil.rmtree(tree.sysfs / "class" / "net" / "eth0")
    add_net(tree.sysfs, "eth0", rx=10, tx=900)
    tree.clock.now += 2.0
    data = dump(await source.poll())
    assert data["network"]["down_bytes_per_s"] == 0
    assert data["network"]["up_bytes_per_s"] == 200


async def test_zero_elapsed_time_gives_no_rate(tree: Tree) -> None:
    source = tree.source()
    await source.poll()
    data = dump(await source.poll())  # the clock stands still
    assert data["network"]["down_bytes_per_s"] is None
    assert data["network"]["down_history"] == [None, None]
    assert data["cpu"]["pct"] is None  # `/proc/stat` unchanged


async def test_missing_disk_path_gives_null_disk(tree: Tree) -> None:
    data = dump(await tree.source(disk=tree.disk / "nie-ma").poll())
    assert data["disk"] is None


async def test_proc_stat_failure_keeps_history(tree: Tree) -> None:
    source = tree.source()
    await source.poll()
    write_cpu(tree.proc, user=150, idle=1050)
    tree.clock.now += 2.0
    before = dump(await source.poll())
    stat = (tree.proc / "stat").read_text(encoding="utf-8")
    (tree.proc / "stat").unlink()
    with pytest.raises(SourceFailure) as failure:
        await source.poll()
    assert failure.value.kind == ErrorKind.UNAVAILABLE
    assert failure.value.message == CPU_UNREADABLE == "Brak odczytu /proc/stat"
    (tree.proc / "stat").write_text(stat, encoding="utf-8")
    write_cpu(tree.proc, user=250, idle=1150)
    tree.clock.now += 4.0
    after = dump(await source.poll())
    assert len(after["cpu"]["history"]) == len(before["cpu"]["history"]) + 1
    # The difference against the last successful sample (before the error).
    assert after["cpu"]["history"] == [None, 25, 50]
    assert after["memory"]["history"] == [47, 47, 47]


async def test_meminfo_failure_is_unavailable(tree: Tree) -> None:
    (tree.proc / "meminfo").unlink()
    with pytest.raises(SourceFailure) as failure:
        await tree.source().poll()
    assert failure.value.kind == ErrorKind.UNAVAILABLE
    assert failure.value.message == "Brak odczytu /proc/meminfo"


async def test_process_listing_failure_gives_empty_lists(
    tree: Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(proc: Path, page_size: int) -> None:
        raise PermissionError(13, "Brak dostępu", str(proc))

    real = sysstats.read_processes
    source = tree.source()
    await source.poll()
    monkeypatch.setattr(sysstats, "read_processes", broken)
    write_cpu(tree.proc, user=150, idle=1050)
    tree.clock.now += 2.0
    data = dump(await source.poll())
    assert data["processes"] == {"top_cpu": [], "top_memory": []}
    assert data["cpu"]["pct"] == 25
    monkeypatch.setattr(sysstats, "read_processes", real)
    write_cpu(tree.proc, user=200, idle=1100)
    tree.clock.now += 2.0
    data = dump(await source.poll())
    assert data["processes"]["top_memory"]


async def test_process_names_never_reach_logs(tree: Tree) -> None:
    source = tree.source()
    with capture_logs() as logs:
        await source.poll()
        tree.process(300, SECRET_PROCESS, utime=500, starttime=20, rss=50)
        write_cpu(tree.proc, user=600, idle=1000)
        tree.clock.now += 2.0
        data = dump(await source.poll())
        (tree.proc / "stat").unlink()
        with pytest.raises(SourceFailure):
            await source.poll()
        shutil.rmtree(tree.sysfs / "class" / "hwmon")
        write_cpu(tree.proc, user=700, idle=1100)
        tree.clock.now += 2.0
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
