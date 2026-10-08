"""`integrations.sysstats`: odczyty z `/proc` i `/sys` na fałszywych drzewach (D1)."""

import builtins
import io
import os
from pathlib import Path
from typing import Any

import pytest

from deskstation.integrations import sysstats
from deskstation.integrations.sysstats import (
    CPU_UNREADABLE,
    MEMORY_UNREADABLE,
    CpuTimes,
    ProcSample,
    SysStatsError,
    TempSensor,
    cpu_percent,
    disk_usage,
    disk_usage_of,
    find_cpu_sensor,
    net_rates,
    physical_interfaces,
    read_celsius,
    read_cpu_times,
    read_memory,
    read_net_counters,
    read_processes,
    top_cpu,
    top_memory,
)
from tests.helpers.fake_sysstats import (
    add_hwmon,
    add_net,
    add_stat_process,
    add_thermal_zone,
    minimal_tree,
    write_cpu,
    write_meminfo,
)

PAGE = 4096


@pytest.fixture
def proc(tmp_path: Path) -> Path:
    return tmp_path / "proc"


@pytest.fixture
def sysfs(tmp_path: Path) -> Path:
    path = tmp_path / "sys"
    for name in ("hwmon", "thermal", "net"):
        (path / "class" / name).mkdir(parents=True)
    return path


# --- CPU ---


def test_read_cpu_times_sums_busy_fields_without_guest(proc: Path) -> None:
    proc.mkdir()
    (proc / "stat").write_text("cpu  100 20 30 400 50 6 7 8 9 10\ncpu0 1 1 1 1 1 1 1 1 1 1\n")
    assert read_cpu_times(proc) == CpuTimes(busy=171, total=621)


def test_read_cpu_times_without_file(proc: Path) -> None:
    with pytest.raises(SysStatsError) as info:
        read_cpu_times(proc)
    assert str(info.value) == CPU_UNREADABLE


@pytest.mark.parametrize("content", ["cpu0 1 2 3 4 5 6 7 8\n", "", "cpu  1 2 abc 4 5 6 7 8\n"])
def test_read_cpu_times_bad_content(proc: Path, content: str) -> None:
    proc.mkdir()
    (proc / "stat").write_text(content)
    with pytest.raises(SysStatsError) as info:
        read_cpu_times(proc)
    assert str(info.value) == CPU_UNREADABLE


def test_read_cpu_times_from_helper(proc: Path) -> None:
    write_cpu(proc, user=5, nice=1, system=2, idle=10, iowait=3, irq=1, softirq=1, steal=1)
    assert read_cpu_times(proc) == CpuTimes(busy=11, total=24)


def test_cpu_percent_half() -> None:
    assert cpu_percent(CpuTimes(100, 1000), CpuTimes(150, 1100)) == 50


@pytest.mark.parametrize("total_delta", [0, -5])
def test_cpu_percent_without_time_passing(total_delta: int) -> None:
    assert cpu_percent(CpuTimes(100, 1000), CpuTimes(110, 1000 + total_delta)) is None


@pytest.mark.parametrize(("busy", "total", "expected"), [(1, 3, 33), (1, 200, 1), (199, 200, 100)])
def test_cpu_percent_rounds_half_up(busy: int, total: int, expected: int) -> None:
    assert cpu_percent(CpuTimes(0, 0), CpuTimes(busy, total)) == expected


def test_cpu_percent_is_clamped() -> None:
    assert cpu_percent(CpuTimes(0, 0), CpuTimes(500, 100)) == 100
    assert cpu_percent(CpuTimes(500, 1000), CpuTimes(400, 1100)) == 0


# --- pamięć ---


def test_read_memory(proc: Path) -> None:
    write_meminfo(
        proc,
        total_kb=33554432,
        available_kb=17825792,
        swap_total_kb=8388608,
        swap_free_kb=8126464,
    )
    info = read_memory(proc)
    assert info.used_bytes == 16106127360
    assert info.total_bytes == 34359738368
    assert info.pct == 47
    assert info.swap_used_bytes == 268435456
    assert info.swap_total_bytes == 8589934592


def test_read_memory_without_swap_lines(proc: Path) -> None:
    proc.mkdir()
    (proc / "meminfo").write_text("MemTotal: 1000 kB\nMemAvailable: 400 kB\n")
    info = read_memory(proc)
    assert (info.swap_total_bytes, info.swap_used_bytes) == (0, 0)
    assert info.used_bytes == 600 * 1024


def test_read_memory_available_above_total(proc: Path) -> None:
    write_meminfo(proc, total_kb=1000, available_kb=2000)
    info = read_memory(proc)
    assert (info.used_bytes, info.pct) == (0, 0)


@pytest.mark.parametrize(
    "content",
    ["MemTotal: 1000 kB\n", "MemTotal: 0 kB\nMemAvailable: 0 kB\n", "MemAvailable: 1 kB\n"],
)
def test_read_memory_bad_content(proc: Path, content: str) -> None:
    proc.mkdir()
    (proc / "meminfo").write_text(content)
    with pytest.raises(SysStatsError) as info:
        read_memory(proc)
    assert str(info.value) == MEMORY_UNREADABLE


def test_read_memory_without_file(proc: Path) -> None:
    with pytest.raises(SysStatsError) as info:
        read_memory(proc)
    assert str(info.value) == MEMORY_UNREADABLE


# --- czujnik ---


def test_coretemp_package_sensor(sysfs: Path) -> None:
    add_hwmon(sysfs, 3, "coretemp", {"Core 0": 70000, "Package id 0": 65500})
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None
    assert sensor.description == "coretemp: Package id 0"
    assert read_celsius(sensor) == 66


def test_celsius_rounds_half_up(sysfs: Path) -> None:
    directory = add_hwmon(sysfs, 0, "coretemp", {"Package id 0": 65499})
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None
    assert read_celsius(sensor) == 65
    (directory / "temp1_input").write_text("-50500\n")
    assert read_celsius(sensor) == -50


@pytest.mark.parametrize("chip", ["k10temp", "zenpower"])
def test_amd_prefers_tdie_over_tctl(sysfs: Path, chip: str) -> None:
    add_hwmon(sysfs, 0, chip, {"Tctl": 80000, "Tdie": 70000})
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None and sensor.description == f"{chip}: Tdie"
    assert read_celsius(sensor) == 70


@pytest.mark.parametrize("chip", ["k10temp", "zenpower"])
def test_amd_falls_back_to_tctl(sysfs: Path, chip: str) -> None:
    add_hwmon(sysfs, 0, chip, {"Tctl": 80000})
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None and sensor.description == f"{chip}: Tctl"


def test_sensor_priority_order(sysfs: Path) -> None:
    add_thermal_zone(sysfs, 0, "acpitz", 99000)
    add_thermal_zone(sysfs, 1, "x86_pkg_temp", 41000)
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None and sensor.description == "thermal_zone: x86_pkg_temp"
    assert read_celsius(sensor) == 41
    add_hwmon(sysfs, 0, "zenpower", {"Tdie": 50000})
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None and sensor.description == "zenpower: Tdie"
    add_hwmon(sysfs, 1, "k10temp", {"Tdie": 51000})
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None and sensor.description == "k10temp: Tdie"
    add_hwmon(sysfs, 2, "coretemp", {"Package id 0": 52000})
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None and sensor.description == "coretemp: Package id 0"


def test_only_acpitz_gives_none(sysfs: Path) -> None:
    add_thermal_zone(sysfs, 0, "acpitz", 40000)
    assert find_cpu_sensor(sysfs) is None


def test_no_sensor_in_empty_sysfs(sysfs: Path, tmp_path: Path) -> None:
    assert find_cpu_sensor(sysfs) is None
    assert find_cpu_sensor(tmp_path / "missing") is None


def test_second_coretemp_chip_with_package_zero(sysfs: Path) -> None:
    add_hwmon(sysfs, 1, "coretemp", {"Package id 1": 61000})
    add_hwmon(sysfs, 2, "coretemp", {"Package id 0": 62000})
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None
    assert sensor.input_path.parent.name == "hwmon2"
    assert read_celsius(sensor) == 62


def test_chips_are_visited_in_numeric_order(sysfs: Path) -> None:
    add_hwmon(sysfs, 10, "coretemp", {"Package id 0": 10000})
    add_hwmon(sysfs, 9, "coretemp", {"Package id 0": 9000})
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None and sensor.input_path.parent.name == "hwmon9"


def test_dell_smm_alone_gives_none(sysfs: Path) -> None:
    add_hwmon(sysfs, 0, "dell_smm", {"CPU": 55000})
    assert find_cpu_sensor(sysfs) is None


def test_dell_smm_next_to_coretemp(sysfs: Path) -> None:
    add_hwmon(sysfs, 0, "dell_smm", {"CPU": 55000})
    add_hwmon(sysfs, 1, "coretemp", {"Package id 0": 60000})
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None and sensor.description == "coretemp: Package id 0"


def test_dell_smm_directory_is_never_read_beyond_name(
    sysfs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dell = add_hwmon(sysfs, 0, "dell_smm", {"CPU": 55000})
    add_hwmon(sysfs, 1, "coretemp", {"Package id 0": 60000})
    opened: list[str] = []
    real_open = io.open

    def spy(file: Any, *args: Any, **kwargs: Any) -> Any:
        opened.append(os.fspath(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", spy)
    monkeypatch.setattr(builtins, "open", spy)
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None
    assert [Path(p).name for p in opened if Path(p).parent == dell] == ["name"]


def test_hwmon_without_name_is_skipped(sysfs: Path) -> None:
    broken = add_hwmon(sysfs, 0, "coretemp", {"Package id 0": 70000})
    (broken / "name").unlink()
    add_hwmon(sysfs, 1, "coretemp", {"Package id 0": 60000})
    sensor = find_cpu_sensor(sysfs)
    assert sensor is not None and sensor.input_path.parent.name == "hwmon1"


def test_read_celsius_failures(tmp_path: Path) -> None:
    bad = tmp_path / "temp"
    bad.write_text("abc\n")
    assert read_celsius(TempSensor(bad, "x")) is None
    assert read_celsius(TempSensor(tmp_path / "missing", "x")) is None
    for text, expected in (("151000", None), ("-51000", None), ("-50000", -50), ("150000", 150)):
        bad.write_text(text)
        assert read_celsius(TempSensor(bad, "x")) == expected


# --- sieć ---


def test_physical_interfaces(sysfs: Path) -> None:
    add_net(sysfs, "lo", rx=1, tx=1, physical=False)
    add_net(sysfs, "docker0", rx=1, tx=1, physical=False)
    add_net(sysfs, "veth1", rx=1, tx=1, physical=False)
    add_net(sysfs, "wlp0s20f3", rx=1, tx=1)
    add_net(sysfs, "enp0s31f6", rx=1, tx=1)
    assert physical_interfaces(sysfs) == ["enp0s31f6", "wlp0s20f3"]


def test_physical_interfaces_without_class_net(tmp_path: Path) -> None:
    assert physical_interfaces(tmp_path) == []


def test_read_net_counters_skips_unreadable_interface(sysfs: Path) -> None:
    add_net(sysfs, "eth0", rx=10, tx=20)
    broken = add_net(sysfs, "eth1", rx=1, tx=2)
    (broken / "statistics" / "tx_bytes").unlink()
    assert read_net_counters(sysfs, ["eth0", "eth1", "eth2"]) == {"eth0": (10, 20)}


def test_net_rates_single_interface() -> None:
    assert net_rates({"eth": (1000, 500)}, {"eth": (3048, 1524)}, 2.0) == (1024, 512)


def test_net_rates_counter_reset_counts_as_zero() -> None:
    assert net_rates({"eth": (1000, 500)}, {"eth": (10, 1500)}, 1.0) == (0, 1000)


def test_net_rates_ignores_interface_only_in_cur() -> None:
    cur = {"eth": (100, 100), "usb0": (999999, 999999)}
    assert net_rates({"eth": (0, 0)}, cur, 1.0) == (100, 100)


def test_net_rates_sums_interfaces() -> None:
    prev = {"a": (0, 0), "b": (0, 0)}
    cur = {"a": (100, 10), "b": (50, 5)}
    assert net_rates(prev, cur, 1.0) == (150, 15)


def test_net_rates_rounds_half_up() -> None:
    assert net_rates({"eth": (0, 0)}, {"eth": (3, 1)}, 2.0) == (2, 1)


@pytest.mark.parametrize("elapsed", [0.0, -1.0])
def test_net_rates_without_time_passing(elapsed: float) -> None:
    assert net_rates({"eth": (0, 0)}, {"eth": (10, 10)}, elapsed) is None


def test_net_rates_without_common_interfaces_is_zero() -> None:
    assert net_rates({"a": (1, 1)}, {"b": (5, 5)}, 1.0) == (0, 0)


# --- dysk ---


def statvfs(frsize: int, blocks: int, bfree: int, bavail: int) -> os.statvfs_result:
    return os.statvfs_result((frsize, frsize, blocks, bfree, bavail, 0, 0, 0, 0, 255))


def test_disk_usage_of_matches_df() -> None:
    usage = disk_usage_of("/", statvfs(4096, 1000, 300, 250))
    assert usage.path == "/"
    assert usage.used_bytes == 2867200
    assert usage.total_bytes == 4096000
    assert usage.pct == 74


def test_disk_usage_of_zero_denominator() -> None:
    assert disk_usage_of("/", statvfs(4096, 0, 0, 0)).pct == 0


def test_disk_usage_of_missing_path() -> None:
    assert disk_usage(Path("/nonexistent-deskstation")) is None


def test_disk_usage_of_real_directory(tmp_path: Path) -> None:
    usage = disk_usage(tmp_path)
    assert usage is not None and 0 <= usage.pct <= 100 and usage.path == str(tmp_path)


# --- procesy ---


def test_read_processes_sample(proc: Path) -> None:
    add_stat_process(
        proc,
        12,
        "my proc) x",
        utime=100,
        stime=50,
        starttime=777,
        resident_pages=300,
        shared_pages=100,
    )
    assert read_processes(proc, PAGE) == {(12, 777): ProcSample("my proc) x", 150, 200 * PAGE)}


@pytest.mark.parametrize(
    ("comm", "expected"),
    [
        (b"caf\xe9", "caf�"),
        ("a\tb", "a b"),
        ("x" * 40, "x" * 32),
        ("", "?"),
        ("a\x1b[31mb", "a [31mb"),
    ],
)
def test_process_names_are_safe(proc: Path, comm: str | bytes, expected: str) -> None:
    add_stat_process(proc, 5, comm, utime=1, starttime=2)
    [sample] = read_processes(proc, PAGE).values()
    assert sample.name == expected


def test_read_processes_skips_broken_entries(proc: Path) -> None:
    add_stat_process(proc, 1, "ok", utime=1, starttime=1)
    no_statm = add_stat_process(proc, 2, "nostatm", utime=1, starttime=2)
    (no_statm / "statm").unlink()
    short = add_stat_process(proc, 3, "short", utime=1, starttime=3)
    (short / "stat").write_text("3 (short) S 1 1 1 0 -1 0 0 0\n")
    (proc / "4").mkdir()
    (proc / "self").mkdir()
    (proc / "sys").mkdir()
    bad = add_stat_process(proc, 6, "bad", utime=1, starttime=6)
    (bad / "statm").write_text("1 x y\n")
    assert list(read_processes(proc, PAGE)) == [(1, 1)]


def test_resident_below_shared_is_zero_memory(proc: Path) -> None:
    add_stat_process(proc, 1, "p", utime=1, starttime=1, resident_pages=10, shared_pages=50)
    assert read_processes(proc, PAGE)[(1, 1)].memory_bytes == 0


# --- top CPU ---


def sample(name: str, ticks: int, memory: int = 0) -> ProcSample:
    return ProcSample(name, ticks, memory)


PREV = {
    (1, 10): sample("chrome", 100),
    (2, 11): sample("chrome", 50),
    (3, 12): sample("gnome-shell", 30),
}


def test_top_cpu_groups_by_name_and_counts_new_process() -> None:
    cur = {
        (1, 10): sample("chrome", 130),
        (2, 11): sample("chrome", 70),
        (3, 12): sample("gnome-shell", 40),
        (4, 20): sample("cc1", 25),
    }
    assert top_cpu(PREV, cur, 400, 3) == [("chrome", 13), ("cc1", 6), ("gnome-shell", 3)]


def test_top_cpu_ignores_old_key_missing_from_prev() -> None:
    cur = {**PREV, (5, 5): sample("old", 999)}
    assert top_cpu(PREV, cur, 400, 3) == []


def test_top_cpu_reused_pid_counts_new_process_from_zero() -> None:
    prev = {(7, 100): sample("a", 500)}
    cur = {(7, 300): sample("b", 20)}
    assert top_cpu(prev, cur, 100, 3) == [("b", 20)]


def test_top_cpu_decreasing_ticks_give_no_entry() -> None:
    assert top_cpu({(1, 10): sample("a", 100)}, {(1, 10): sample("a", 50)}, 100, 3) == []


def test_top_cpu_ties_by_name_and_limit() -> None:
    prev = {(1, 1): sample("b", 0), (2, 2): sample("a", 0), (3, 3): sample("c", 0)}
    cur = {(1, 1): sample("b", 10), (2, 2): sample("a", 10), (3, 3): sample("c", 10)}
    assert top_cpu(prev, cur, 100, 2) == [("a", 10), ("b", 10)]
    assert top_cpu(prev, cur, 100, 0) == []


def test_top_cpu_without_total_or_prev() -> None:
    cur = {(1, 10): sample("chrome", 130)}
    assert top_cpu(PREV, cur, 0, 3) == []
    assert top_cpu(PREV, cur, -5, 3) == []
    assert top_cpu({}, cur, 400, 3) == []


def test_top_cpu_group_above_hundred_percent_is_clamped() -> None:
    prev = {(1, 1): sample("a", 0), (2, 2): sample("a", 0)}
    cur = {(1, 1): sample("a", 80), (2, 2): sample("a", 80)}
    assert top_cpu(prev, cur, 100, 3) == [("a", 100)]


# --- top RAM ---


def test_top_memory_sums_and_orders() -> None:
    cur = {
        (1, 1): sample("a", 0, 100),
        (2, 2): sample("b", 0, 300),
        (3, 3): sample("a", 0, 200),
        (4, 4): sample("c", 0, 300),
        (5, 5): sample("zero", 0, 0),
    }
    assert top_memory(cur, 3) == [("a", 300), ("b", 300), ("c", 300)]
    assert top_memory(cur, 2) == [("a", 300), ("b", 300)]
    assert top_memory(cur, 10) == [("a", 300), ("b", 300), ("c", 300)]


# --- drzewo strażnika ---


def test_guard_tree_is_readable(tmp_path: Path) -> None:
    proc, sysfs, disk = minimal_tree(tmp_path / "other")
    assert read_cpu_times(proc).total > 0
    assert read_memory(proc).total_bytes > 0
    assert find_cpu_sensor(sysfs) is None
    assert physical_interfaces(sysfs) == []
    assert disk_usage(disk) is not None


def test_guard_points_module_constants_into_tmp(tmp_path: Path) -> None:
    for path in (sysstats.PROC, sysstats.SYSFS, sysstats.DISK_PATH):
        assert tmp_path in path.parents
