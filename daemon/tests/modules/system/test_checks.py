"""`doctor` line of the system module."""

from pathlib import Path

import pytest

from tests.helpers.config import make_config
from tests.helpers.doctor_lines import line, lines
from tests.helpers.fake_sysstats import add_hwmon, add_net, minimal_tree
from tests.helpers.platform import fake_platform
from zerknij.doctor import module_checks
from zerknij.modules.system import MODULE
from zerknij.modules.system.checks import check_system_stats
from zerknij.platform.linux.stats import LinuxSystemStats, disk_usage

pytestmark = pytest.mark.linux_only


def tree_stats(tmp_path: Path, *, disk_path: Path | None = None) -> tuple[LinuxSystemStats, Path]:
    """`LinuxSystemStats` on a minimal tree: (stats, sysfs)."""
    proc, sysfs, disk = minimal_tree(tmp_path / "stats")
    stats = LinuxSystemStats(
        proc=proc, sysfs=sysfs, disk_path=disk if disk_path is None else disk_path
    )
    return stats, sysfs


async def test_system_stats_on_minimal_tree(tmp_path: Path) -> None:
    stats, _ = tree_stats(tmp_path)
    check = await check_system_stats(stats)
    disk = tmp_path / "stats" / "disk"
    pct = disk_usage(disk)
    assert pct is not None
    assert (
        line(check)
        == "✔ statystyki komputera: temperatura CPU: brak czujnika; sieć: brak interfejsów fizycznych; "
        f"dysk {disk}: {pct.pct}%"
    )


async def test_system_stats_with_sensor_and_interfaces(tmp_path: Path) -> None:
    stats, sysfs = tree_stats(tmp_path)
    add_hwmon(sysfs, 0, "coretemp", {"Package id 0": 60000})
    add_net(sysfs, "wlp0s20f3", rx=1, tx=1)
    add_net(sysfs, "enp0s31f6", rx=1, tx=1)
    add_net(sysfs, "docker0", rx=1, tx=1, physical=False)
    check = await check_system_stats(stats)
    assert line(check).startswith(
        "✔ statystyki komputera: "
        "temperatura CPU: coretemp: Package id 0; sieć: enp0s31f6, wlp0s20f3; dysk "
    )


async def test_system_stats_without_disk_data(tmp_path: Path) -> None:
    stats, _ = tree_stats(tmp_path, disk_path=Path("/nonexistent-zerknij"))
    check = await check_system_stats(stats)
    assert line(check).startswith("✔ statystyki komputera: ")
    assert line(check).endswith("; dysk /nonexistent-zerknij: brak danych")


@pytest.mark.parametrize(
    ("missing", "message"),
    [("stat", "Brak odczytu /proc/stat"), ("meminfo", "Brak odczytu /proc/meminfo")],
)
async def test_system_stats_unreadable_proc(tmp_path: Path, missing: str, message: str) -> None:
    stats, _ = tree_stats(tmp_path)
    (tmp_path / "stats" / "proc" / missing).unlink()
    assert line(await check_system_stats(stats)) == f"✘ statystyki komputera: {message}"


async def test_system_stats_without_capability() -> None:
    assert (
        line(await check_system_stats(None))
        == "✘ statystyki komputera: Brak SystemStats na tej platformie"
    )


async def test_module_gives_one_line(tmp_path: Path) -> None:
    stats, _ = tree_stats(tmp_path)
    checks, _ = await module_checks(make_config(), None, fake_platform(stats=stats), [MODULE])
    assert len(checks) == 1
    assert line(checks[0]).startswith(
        "✔ statystyki komputera: temperatura CPU: brak czujnika; sieć: "
    )


async def test_module_without_the_capability_gives_the_platform_reason() -> None:
    # Written in config.yaml: a module the user asked for that cannot run here is a ✘.
    checks, _ = await module_checks(make_config(system={}), None, fake_platform(), [MODULE])
    assert lines(checks) == ["✘ moduł system: Wymaga SystemStats, niedostępne na tej platformie"]


async def test_module_switched_off_gives_the_config_reason(tmp_path: Path) -> None:
    stats, _ = tree_stats(tmp_path)
    checks, _ = await module_checks(
        make_config(system={"enabled": False}), None, fake_platform(stats=stats), [MODULE]
    )
    assert lines(checks) == ["✔ moduł system: Wyłączony w config.yaml (enabled: false)"]
