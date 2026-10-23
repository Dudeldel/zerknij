"""Pure logic of the Windows statistics (`stats_logic`): psutil-shaped values, tested on both
systems.
"""

import pytest

from zerknij.platform.stats import CpuTimes, DiskUsage, MemoryInfo, ProcSample, StatsError
from zerknij.platform.windows import stats_logic

# psutil's `cpu_times()` on Windows, in seconds, summed over all CPUs.
FIELDS = {"user": 10.0, "system": 5.5, "idle": 80.25, "interrupt": 0.5, "dpc": 0.25}


def test_cpu_total_is_user_system_idle() -> None:
    assert stats_logic.TICKS_PER_SECOND == 100
    # `interrupt` and `dpc` are part of `system` (live check W9: user + system + idle is the wall
    # time times the CPU count), so adding them would count that time twice.
    assert stats_logic.cpu_times(FIELDS).total == 9575  # 95.75 s in hundredths


def test_busy_excludes_idle() -> None:
    assert stats_logic.cpu_times(FIELDS) == CpuTimes(busy=1550, total=9575)
    assert stats_logic.cpu_times({"user": 1.0, "idle": 3.0}) == CpuTimes(busy=100, total=400)
    # Without an `idle` field everything counts as busy.
    assert stats_logic.cpu_times({"user": 1.0}) == CpuTimes(busy=100, total=100)


def test_cpu_ticks_are_rounded_not_truncated() -> None:
    # 0.29 s is 28.999999999999996 hundredths in floating point.
    assert stats_logic.cpu_times({"user": 0.29, "idle": 0.0}).total == 29


def test_memory_percent_half_up() -> None:
    info = stats_logic.memory(total=200, used=101, swap_total=10, swap_used=3)
    assert info == MemoryInfo(
        total_bytes=200, used_bytes=101, pct=51, swap_total_bytes=10, swap_used_bytes=3
    )  # 50.5 % rounds up
    assert stats_logic.memory(total=1000, used=1004, swap_total=0, swap_used=0).pct == 100
    assert stats_logic.memory(total=1000, used=-5, swap_total=-1, swap_used=-1) == MemoryInfo(
        total_bytes=1000, used_bytes=0, pct=0, swap_total_bytes=0, swap_used_bytes=0
    )


def test_memory_without_total_is_a_stats_error() -> None:
    with pytest.raises(StatsError):
        stats_logic.memory(total=0, used=0, swap_total=0, swap_used=0)


def test_disk_usage() -> None:
    assert stats_logic.disk("C:\\", used=50, total=200) == DiskUsage(
        path="C:\\", used_bytes=50, total_bytes=200, pct=25
    )
    assert stats_logic.disk("C:\\", used=1, total=0).pct == 0


def test_virtual_interfaces_ignored() -> None:
    counters = {
        "Loopback Pseudo-Interface 1": (5, 5),
        "loopback pseudo-interface 2": (6, 6),
        "Połączenie lokalne* 11": (1, 1),  # Wi-Fi Direct, Polish Windows
        "Local Area Connection* 12": (2, 2),  # the same adapter, English Windows
        "Ethernet": (1000, 200),
        "Wi-Fi 2": (7, 8),
    }
    result = stats_logic.network(counters, stats_logic.IGNORED_INTERFACE_PREFIXES)
    assert result == {"Ethernet": (1000, 200), "Wi-Fi 2": (7, 8)}
    assert stats_logic.IGNORED_INTERFACE_PREFIXES == (
        "Loopback",
        "Połączenie lokalne*",
        "Local Area Connection*",
    )
    assert stats_logic.network(counters, ()) == counters


def test_proc_key_distinguishes_reused_pid() -> None:
    first = stats_logic.proc_key(4242, 1_700_000_000.5)
    reused = stats_logic.proc_key(4242, 1_700_000_900.25)
    assert first == (4242, 1_700_000_000_500)
    assert first != reused
    assert reused[0] == first[0]


def test_proc_name_without_exe() -> None:
    assert stats_logic.proc_sample("chrome.exe", 1.0, 0.5, 4096) == ProcSample(
        name="chrome", ticks=150, memory_bytes=4096
    )
    assert stats_logic.proc_sample("Code.EXE", 0.0, 0.0, 1).name == "Code"
    assert stats_logic.proc_sample("System Idle Process", 0.0, 0.0, 0).name == "System Idle Process"
    assert stats_logic.proc_sample(".exe", 0.0, 0.0, 0).name == "?"
    assert stats_logic.proc_sample("a" * 80 + ".exe", 0.0, 0.0, 0).name == "a" * 32
    assert stats_logic.proc_sample("x\ny\x00z.exe", 0.0, 0.0, -3) == ProcSample("x y z", 0, 0)


def test_describe_matches_linux_format() -> None:
    disk = DiskUsage(path="C:\\", used_bytes=1, total_bytes=2, pct=42)
    assert stats_logic.describe(["Ethernet", "Wi-Fi"], disk) == (
        "temperatura CPU: brak czujnika; sieć: Ethernet, Wi-Fi; dysk C:\\: 42%"
    )
    assert stats_logic.describe([], None, disk_path="C:\\") == (
        "temperatura CPU: brak czujnika; sieć: brak interfejsów fizycznych; dysk C:\\: brak danych"
    )
