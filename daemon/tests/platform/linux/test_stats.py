"""`platform.linux.stats`: reads from `/proc` and `/sys` on fake trees (D1)."""

import builtins
import io
import os
from pathlib import Path
from typing import Any

import pytest

from tests.helpers.fake_sysstats import (
    add_hwmon,
    add_net,
    add_stat_process,
    add_thermal_zone,
    minimal_tree,
    write_cpu,
    write_meminfo,
)
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux.stats import (
    CPU_UNREADABLE,
    MEMORY_UNREADABLE,
    LinuxSystemStats,
    TempSensor,
    disk_usage,
    disk_usage_of,
    find_cpu_sensor,
    physical_interfaces,
    read_celsius,
    read_cpu_times,
    read_memory,
    read_net_counters,
    read_processes,
)
from zerknij.platform.stats import CpuTimes, ProcSample, StatsError, StatsReading

pytestmark = pytest.mark.linux_only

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
    with pytest.raises(StatsError) as info:
        read_cpu_times(proc)
    assert str(info.value) == CPU_UNREADABLE


@pytest.mark.parametrize("content", ["cpu0 1 2 3 4 5 6 7 8\n", "", "cpu  1 2 abc 4 5 6 7 8\n"])
def test_read_cpu_times_bad_content(proc: Path, content: str) -> None:
    proc.mkdir()
    (proc / "stat").write_text(content)
    with pytest.raises(StatsError) as info:
        read_cpu_times(proc)
    assert str(info.value) == CPU_UNREADABLE


def test_read_cpu_times_from_helper(proc: Path) -> None:
    write_cpu(proc, user=5, nice=1, system=2, idle=10, iowait=3, irq=1, softirq=1, steal=1)
    assert read_cpu_times(proc) == CpuTimes(busy=11, total=24)


# --- memory ---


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
    with pytest.raises(StatsError) as info:
        read_memory(proc)
    assert str(info.value) == MEMORY_UNREADABLE


def test_read_memory_without_file(proc: Path) -> None:
    with pytest.raises(StatsError) as info:
        read_memory(proc)
    assert str(info.value) == MEMORY_UNREADABLE


# --- sensor ----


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


# --- network ---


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


# --- disk ---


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
    assert disk_usage(Path("/nonexistent-zerknij")) is None


def test_disk_usage_of_real_directory(tmp_path: Path) -> None:
    usage = disk_usage(tmp_path)
    assert usage is not None and 0 <= usage.pct <= 100 and usage.path == str(tmp_path)


# --- processes ---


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


# --- LinuxSystemStats ---


def tree_stats(root: Path, *, disk_path: Path | None = None) -> tuple[LinuxSystemStats, Path, Path]:
    """`LinuxSystemStats` on a minimal tree: (stats, proc, sysfs)."""
    proc, sysfs, disk = minimal_tree(root)
    stats = LinuxSystemStats(
        proc=proc, sysfs=sysfs, disk_path=disk if disk_path is None else disk_path, page_size=PAGE
    )
    return stats, proc, sysfs


def test_read_whole_sample(tmp_path: Path) -> None:
    stats, proc, sysfs = tree_stats(tmp_path)
    write_meminfo(proc, total_kb=1000, available_kb=530, swap_total_kb=200, swap_free_kb=150)
    add_hwmon(sysfs, 1, "coretemp", {"Package id 0": 55000})
    add_net(sysfs, "eth0", rx=1000, tx=500)
    add_net(sysfs, "veth1", rx=7, tx=7, physical=False)
    add_stat_process(
        proc, 100, "chrome", utime=50, starttime=10, resident_pages=310, shared_pages=10
    )
    reading = stats.read()
    assert reading == StatsReading(
        cpu=CpuTimes(busy=100, total=1000),
        memory=read_memory(proc),
        celsius=55,
        sensor="coretemp: Package id 0",
        net={"eth0": (1000, 500)},
        disk=disk_usage(tmp_path / "disk"),
        processes={(100, 10): ProcSample("chrome", 50, 300 * PAGE)},
    )


def test_read_without_sensor_searches_again(tmp_path: Path) -> None:
    stats, _, sysfs = tree_stats(tmp_path)
    first = stats.read()
    assert (first.sensor, first.celsius) == (None, None)
    add_hwmon(sysfs, 3, "coretemp", {"Package id 0": 55000})
    second = stats.read()
    assert (second.sensor, second.celsius) == ("coretemp: Package id 0", 55)


def test_known_sensor_is_not_searched_again(tmp_path: Path) -> None:
    stats, _, sysfs = tree_stats(tmp_path)
    add_hwmon(sysfs, 1, "coretemp", {"Package id 0": 55000})
    stats.read()
    add_hwmon(sysfs, 0, "k10temp", {"Tdie": 70000})  # would win a new search
    assert stats.read().sensor == "coretemp: Package id 0"


def test_sensor_read_failure_keeps_sensor_then_searches_again(tmp_path: Path) -> None:
    stats, _, sysfs = tree_stats(tmp_path)
    package = add_hwmon(sysfs, 1, "coretemp", {"Package id 0": 55000}) / "temp1_input"
    assert stats.read().celsius == 55
    package.unlink()
    failed = stats.read()
    # A sensor known from the previous read, the read failed.
    assert (failed.sensor, failed.celsius) == ("coretemp: Package id 0", None)
    package.write_text("61000\n", encoding="utf-8")
    assert (stats.read().sensor, stats.read().celsius) == ("coretemp: Package id 0", 61)


@pytest.mark.parametrize(
    ("missing", "message"), [("stat", CPU_UNREADABLE), ("meminfo", MEMORY_UNREADABLE)]
)
def test_read_raises_stats_error(tmp_path: Path, missing: str, message: str) -> None:
    stats, proc, _ = tree_stats(tmp_path)
    (proc / missing).unlink()
    with pytest.raises(StatsError) as error:
        stats.read()
    assert str(error.value) == message


def test_read_with_missing_disk_and_net(tmp_path: Path) -> None:
    stats, _, sysfs = tree_stats(tmp_path, disk_path=tmp_path / "nie-ma")
    (sysfs / "class" / "net").rmdir()
    reading = stats.read()
    assert (reading.disk, reading.net) == (None, {})


def test_process_listing_failure_gives_no_processes(tmp_path: Path) -> None:
    stats, proc, _ = tree_stats(tmp_path)
    add_stat_process(proc, 100, "chrome", utime=50, starttime=10)
    proc.chmod(0o300)  # listing fails, files stay readable
    try:
        reading = stats.read()
    finally:
        proc.chmod(0o700)
    assert reading.processes == {}


def test_page_size_defaults_to_sysconf(tmp_path: Path) -> None:
    proc, sysfs, disk = minimal_tree(tmp_path)
    add_stat_process(proc, 1, "p", utime=1, starttime=1, resident_pages=3, shared_pages=1)
    stats = LinuxSystemStats(proc=proc, sysfs=sysfs, disk_path=disk)
    assert stats.read().processes[(1, 1)].memory_bytes == 2 * os.sysconf("SC_PAGE_SIZE")


def test_describe(tmp_path: Path) -> None:
    stats, _, sysfs = tree_stats(tmp_path)
    usage = disk_usage(tmp_path / "disk")
    assert usage is not None
    assert stats.describe() == (
        "temperatura CPU: brak czujnika; sieć: brak interfejsów fizycznych; "
        f"dysk {tmp_path / 'disk'}: {usage.pct}%"
    )
    add_hwmon(sysfs, 0, "coretemp", {"Package id 0": 60000})
    add_net(sysfs, "wlp0s20f3", rx=1, tx=1)
    add_net(sysfs, "enp0s31f6", rx=1, tx=1)
    add_net(sysfs, "docker0", rx=1, tx=1, physical=False)
    assert stats.describe().startswith(
        "temperatura CPU: coretemp: Package id 0; sieć: enp0s31f6, wlp0s20f3; dysk "
    )


def test_describe_without_disk_data(tmp_path: Path) -> None:
    stats, _, _ = tree_stats(tmp_path, disk_path=Path("/nonexistent-zerknij"))
    assert stats.describe().endswith("; dysk /nonexistent-zerknij: brak danych")


@pytest.mark.parametrize(
    ("missing", "message"), [("stat", CPU_UNREADABLE), ("meminfo", MEMORY_UNREADABLE)]
)
def test_describe_raises_stats_error(tmp_path: Path, missing: str, message: str) -> None:
    stats, proc, _ = tree_stats(tmp_path)
    (proc / missing).unlink()
    with pytest.raises(StatsError) as error:
        stats.describe()
    assert str(error.value) == message


# --- guard tree ---


def test_guard_tree_is_readable(tmp_path: Path) -> None:
    proc, sysfs, disk = minimal_tree(tmp_path / "other")
    assert read_cpu_times(proc).total > 0
    assert read_memory(proc).total_bytes > 0
    assert find_cpu_sensor(sysfs) is None
    assert physical_interfaces(sysfs) == []
    assert disk_usage(disk) is not None


def test_default_platform_reads_the_guard_tree(tmp_path: Path) -> None:
    """`linux_platform()` (also the one `make_daemon` uses) never reads the real `/proc`."""
    stats = linux_platform().stats
    assert isinstance(stats, LinuxSystemStats)
    reading = stats.read()
    assert reading.memory.total_bytes == 1000 * 1024  # the minimal tree, not this machine
    assert reading.sensor is None and reading.net == {}
    assert f"dysk {tmp_path / 'guard-sysstats' / 'disk'}: " in stats.describe()
