"""Fake `/proc` and `/sys` trees for `integrations.sysstats` (never real files)."""

from pathlib import Path


def write_cpu(
    proc: Path,
    *,
    user: int,
    nice: int = 0,
    system: int = 0,
    idle: int,
    iowait: int = 0,
    irq: int = 0,
    softirq: int = 0,
    steal: int = 0,
) -> None:
    """`<proc>/stat` with one `cpu` line (as in the kernel: two spaces after the name)."""
    proc.mkdir(parents=True, exist_ok=True)
    fields = (user, nice, system, idle, iowait, irq, softirq, steal, 0, 0)
    (proc / "stat").write_text(f"cpu  {' '.join(map(str, fields))}\n", encoding="utf-8")


def write_meminfo(
    proc: Path,
    *,
    total_kb: int,
    available_kb: int,
    swap_total_kb: int = 0,
    swap_free_kb: int = 0,
) -> None:
    proc.mkdir(parents=True, exist_ok=True)
    lines = [
        f"MemTotal:       {total_kb} kB",
        f"MemAvailable:   {available_kb} kB",
        f"SwapTotal:      {swap_total_kb} kB",
        f"SwapFree:       {swap_free_kb} kB",
    ]
    (proc / "meminfo").write_text("\n".join(lines) + "\n", encoding="utf-8")


def add_stat_process(
    proc: Path,
    pid: int,
    comm: str | bytes,
    *,
    utime: int,
    stime: int = 0,
    starttime: int,
    resident_pages: int = 0,
    shared_pages: int = 0,
) -> Path:
    """Process directory with `stat` (field 3 is state, `utime` 14, `starttime` 22) and `statm`."""
    directory = proc / str(pid)
    directory.mkdir(parents=True)
    name = comm if isinstance(comm, bytes) else comm.encode()
    # After the parenthesis: state, ppid, pgrp, session, tty_nr, tpgid, flags, minflt, cminflt,
    # majflt, cmajflt (fields 3–13), then utime, stime, cutime, cstime, priority, nice, threads,
    # itrealvalue (fields 14–21), starttime (22).
    after = ["S", "1", "1", "1", "0", "-1", "0", "0", "0", "0", "0"]
    after += [str(utime), str(stime), "0", "0", "20", "0", "1", "0", str(starttime), "0", "0"]
    (directory / "stat").write_bytes(f"{pid} (".encode() + name + f") {' '.join(after)}\n".encode())
    (directory / "statm").write_text(
        f"1000 {resident_pages} {shared_pages} 0 0 0 0\n", encoding="utf-8"
    )
    return directory


def add_hwmon(sysfs: Path, index: int, name: str, temps: dict[str, int]) -> Path:
    """`class/hwmon/hwmon<index>`: `name` plus `temp<N>_label`/`temp<N>_input` (millidegrees)."""
    directory = sysfs / "class" / "hwmon" / f"hwmon{index}"
    directory.mkdir(parents=True)
    (directory / "name").write_text(f"{name}\n", encoding="utf-8")
    for number, (label, millideg) in enumerate(temps.items(), start=1):
        (directory / f"temp{number}_label").write_text(f"{label}\n", encoding="utf-8")
        (directory / f"temp{number}_input").write_text(f"{millideg}\n", encoding="utf-8")
    return directory


def add_thermal_zone(sysfs: Path, index: int, zone_type: str, millideg: int) -> Path:
    directory = sysfs / "class" / "thermal" / f"thermal_zone{index}"
    directory.mkdir(parents=True)
    (directory / "type").write_text(f"{zone_type}\n", encoding="utf-8")
    (directory / "temp").write_text(f"{millideg}\n", encoding="utf-8")
    return directory


def add_net(sysfs: Path, name: str, *, rx: int, tx: int, physical: bool = True) -> Path:
    """`class/net/<name>` with counters; only physical interfaces have `device`."""
    directory = sysfs / "class" / "net" / name
    (directory / "statistics").mkdir(parents=True)
    (directory / "statistics" / "rx_bytes").write_text(f"{rx}\n", encoding="utf-8")
    (directory / "statistics" / "tx_bytes").write_text(f"{tx}\n", encoding="utf-8")
    if physical:
        (directory / "device").mkdir()
    return directory


def minimal_tree(root: Path) -> tuple[Path, Path, Path]:
    """(proc, sysfs, disk dir): one `cpu` line, four `meminfo` fields, empty `class/*`."""
    proc = root / "proc"
    sysfs = root / "sys"
    disk = root / "disk"
    disk.mkdir(parents=True)
    write_cpu(proc, user=100, idle=900)
    write_meminfo(proc, total_kb=1000, available_kb=500)
    for name in ("hwmon", "thermal", "net"):
        (sysfs / "class" / name).mkdir(parents=True)
    return proc, sysfs, disk
