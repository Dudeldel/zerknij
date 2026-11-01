"""System statistics on Windows (`WindowsSystemStats`) on a fake `psutil` module."""

import os
from pathlib import Path

import psutil
import pytest

from tests.helpers import fake_psutil
from tests.helpers.fake_psutil import FakePsutil, NetCounters
from zerknij.platform.stats import (
    CpuTimes,
    DiskUsage,
    MemoryInfo,
    ProcSample,
    StatsError,
    SystemStats,
)
from zerknij.platform.windows import stats as stats_module
from zerknij.platform.windows import stats_logic
from zerknij.platform.windows.stats import WindowsSystemStats

pytestmark = pytest.mark.windows_only

DISK = Path("C:\\")
CPU_FAILED = "statystyki: błąd psutil (OSError)"


def make(fake: FakePsutil) -> WindowsSystemStats:
    return WindowsSystemStats(psutil_module=fake, disk_path=DISK)


def test_read_maps_cpu_memory_disk_net() -> None:
    fake = FakePsutil()
    fake.net = {
        "Ethernet": NetCounters(bytes_sent=200, bytes_recv=1000, packets_sent=1, packets_recv=2),
        "Loopback Pseudo-Interface 1": NetCounters(9, 9, 9, 9),
        "Wi-Fi": NetCounters(bytes_sent=8, bytes_recv=7, packets_sent=0, packets_recv=0),
    }
    reading = make(fake).read()
    # Every CPU field but `interrupt` and `dpc` (both are part of `system`): 95.75 s, 80.25 idle.
    assert reading.cpu == CpuTimes(busy=1550, total=9575)
    assert reading.memory == MemoryInfo(
        total_bytes=16_000, used_bytes=12_000, pct=75, swap_total_bytes=8_000, swap_used_bytes=2_000
    )
    # Half up from used/total: 96.3 % is 96 (Linux `df` rounds up).
    assert reading.disk == DiskUsage(path="C:\\", used_bytes=963, total_bytes=1_000, pct=96)
    assert fake.disk_paths == ["C:\\"]
    # (rx, tx) per interface, without the loopback.
    assert reading.net == {"Ethernet": (1000, 200), "Wi-Fi": (7, 8)}
    assert reading.processes == {}


def record(
    pid: int,
    name: str,
    created: float = 1_700_000_000.0,
    user: float = 0.0,
    system: float = 0.0,
    rss: int = 0,
) -> stats_logic.ProcessRecord:
    return stats_logic.ProcessRecord(pid, name, created, user, system, rss)


def test_processes_from_one_snapshot() -> None:
    snapshots: list[int] = []

    def read_processes() -> list[stats_logic.ProcessRecord]:
        snapshots.append(1)
        return [
            record(0, "", system=822_055.0, rss=8192),  # the idle process: skipped
            record(4, "", system=6670.5, rss=14_000_000),  # System has no name from the kernel
            record(100, "chrome.exe", created=1_700_000_000.5, user=1.0, system=0.5, rss=4096),
            record(101, "Code.exe", created=1_700_000_001.0, user=2.0, rss=8192),
            record(102, "", rss=1),  # no name: skipped
        ]

    stats = WindowsSystemStats(
        psutil_module=FakePsutil(), read_processes=read_processes, disk_path=DISK
    )
    processes = stats.read().processes
    assert snapshots == [1]
    assert processes == {
        (100, 1_700_000_000_500): ProcSample("chrome", 150, 4096),
        (101, 1_700_000_001_000): ProcSample("Code", 200, 8192),
        (4, 1_700_000_000_000): ProcSample("System", 667_050, 14_000_000),
    }


def test_process_listing_failure_is_empty() -> None:
    def failing() -> list[stats_logic.ProcessRecord]:
        raise OSError("NtQuerySystemInformation 0xc0000005")

    reading = WindowsSystemStats(
        psutil_module=FakePsutil(), read_processes=failing, disk_path=DISK
    ).read()
    assert reading.processes == {}
    assert reading.cpu.total > 0


def test_real_snapshot_has_this_process() -> None:
    """The real `NtQuerySystemInformation` call (read-only): this process with psutil's values."""
    records = {r.pid: r for r in stats_module.read_process_snapshot()}
    me = psutil.Process()
    mine = records[me.pid]
    assert mine.name.lower() == me.name().lower()
    assert abs(mine.create_time - me.create_time()) < 0.01
    assert mine.rss > 0
    assert 4 in records and len(records) > 10


def test_temperature_is_none() -> None:
    reading = make(FakePsutil()).read()
    assert reading.celsius is None
    assert reading.sensor is None


def test_cpu_failure_is_stats_error() -> None:
    fake = FakePsutil()
    fake.cpu = OSError("secret C:\\Users\\someone\\notes.txt")
    with pytest.raises(StatsError) as caught:
        make(fake).read()
    assert str(caught.value) == CPU_FAILED  # no message of the exception, only its class


def test_memory_failure_is_stats_error() -> None:
    fake = FakePsutil()
    fake.memory = RuntimeError("boom")
    with pytest.raises(StatsError) as caught:
        make(fake).read()
    assert str(caught.value) == "statystyki: błąd psutil (RuntimeError)"


def test_memory_without_total_is_stats_error() -> None:
    fake = FakePsutil()
    fake.memory = fake_psutil.VirtualMemory(total=0, available=0, percent=0.0, used=0, free=0)
    with pytest.raises(StatsError):
        make(fake).read()


def test_swap_failure_leaves_swap_empty() -> None:
    fake = FakePsutil()
    fake.swap = OSError("no swap")
    memory = make(fake).read().memory
    assert (memory.swap_total_bytes, memory.swap_used_bytes) == (0, 0)
    assert memory.total_bytes == 16_000


def test_disk_and_net_failures_leave_them_empty() -> None:
    fake = FakePsutil()
    fake.disk = OSError("no disk")
    fake.net = fake_psutil.Error("no counters")
    reading = make(fake).read()
    assert reading.disk is None
    assert reading.net == {}
    assert reading.memory.pct == 75


def test_describe_line() -> None:
    fake = FakePsutil()
    fake.net = {
        "Wi-Fi": NetCounters(0, 0, 0, 0),
        "Ethernet": NetCounters(0, 0, 0, 0),
        "Loopback Pseudo-Interface 1": NetCounters(0, 0, 0, 0),
    }
    assert make(fake).describe() == (
        "temperatura CPU: brak czujnika; sieć: Ethernet, Wi-Fi; dysk C:\\: 96%"
    )


def test_describe_without_disk_and_interfaces() -> None:
    fake = FakePsutil()
    fake.disk = OSError("no disk")
    assert make(fake).describe() == (
        "temperatura CPU: brak czujnika; sieć: brak interfejsów fizycznych; dysk C:\\: brak danych"
    )


def test_describe_cpu_failure_is_stats_error() -> None:
    fake = FakePsutil()
    fake.cpu = OSError("x")
    with pytest.raises(StatsError, match="OSError"):
        make(fake).describe()


def test_describe_network_failure_names_no_interfaces() -> None:
    fake = FakePsutil()
    fake.net = OSError("x")
    assert "sieć: brak interfejsów fizycznych" in make(fake).describe()


def test_default_disk_is_the_system_drive() -> None:
    drive = os.environ.get("SystemDrive", "C:")
    assert stats_module.DEFAULT_DISK_PATH == Path(f"{drive}\\")


def test_is_a_system_stats() -> None:
    stats: SystemStats = make(FakePsutil())
    assert isinstance(stats, WindowsSystemStats)


def test_guard_default_is_a_fake_psutil() -> None:
    """The autouse guard keeps `WindowsSystemStats()` off the real machine."""
    stats = WindowsSystemStats()
    reading = stats.read()
    assert reading.memory.total_bytes == 16_000  # the fake's value, not this machine's
    assert reading.cpu == CpuTimes(busy=1550, total=9575)
    assert reading.processes == {}
    defaults = WindowsSystemStats.__init__.__kwdefaults__ or {}
    assert defaults["read_processes"] is not stats_module.read_process_snapshot
