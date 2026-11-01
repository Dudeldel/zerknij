"""`LinuxSerialPorts.diagnose`: the "ekran USB: ModemManager" line (ModemManager and udev rules)."""

from pathlib import Path

import pytest

from tests.helpers.doctor_lines import line, lines
from tests.helpers.loop_gap import run_with_loop_gap
from zerknij.core.checks import Check
from zerknij.platform.linux import serial
from zerknij.platform.linux.serial import LinuxSerialPorts

pytestmark = pytest.mark.linux_only

RULE = (
    'ATTRS{idVendor}=="303a", ATTRS{idProduct}=="1001", '
    'ENV{ID_MM_DEVICE_IGNORE}="1", TAG+="uaccess"'
)


def rule_dirs(tmp_path: Path, **files: str) -> list[Path]:
    """Two rule directories; `files` is a file name in the first directory -> content."""
    first, second = tmp_path / "rules-a", tmp_path / "rules-b"
    first.mkdir()
    second.mkdir()
    for name, content in files.items():
        (first / name.replace("_", "-")).write_text(content, encoding="utf-8")
    return [first, second, tmp_path / "rules-missing"]


def fake_systemctl(tmp_path: Path, output: str) -> tuple[str, ...]:
    script = tmp_path / "fake-systemctl"
    script.write_text(f"#!/bin/sh\necho {output}\n", encoding="utf-8")
    script.chmod(0o700)
    return (str(script), "is-active", "ModemManager")


async def diagnose(tmp_path: Path, dirs: list[Path], *, active: bool) -> Check:
    ports = LinuxSerialPorts(
        rule_dirs=tuple(dirs),
        modemmanager_command=fake_systemctl(tmp_path, "active" if active else "inactive"),
    )
    [check] = await ports.diagnose()
    return check


async def test_modemmanager_inactive_is_ok(tmp_path: Path) -> None:
    check = await diagnose(tmp_path, rule_dirs(tmp_path), active=False)
    assert line(check) == "✔ ekran USB: ModemManager: nieaktywny"


async def test_modemmanager_active_with_rule_is_ok(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path, **{"70_zerknij_esp.rules": f"# komentarz\n{RULE}\n"})
    check = await diagnose(tmp_path, dirs, active=True)
    assert line(check) == "✔ ekran USB: ModemManager: reguła udev obecna"


async def test_modemmanager_rule_in_second_directory_counts(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path)
    (dirs[1] / "70-x.rules").write_text(RULE + "\n", encoding="utf-8")
    assert (await diagnose(tmp_path, dirs, active=True)).ok


@pytest.mark.parametrize(
    "content",
    [
        "",
        f"# {RULE}\n",
        f"   # {RULE}\n",
        'ATTRS{idVendor}=="303a", ATTRS{idProduct}=="1001", TAG+="uaccess"\n',
        'ATTRS{idVendor}=="1234", ENV{ID_MM_DEVICE_IGNORE}="1"\n',
    ],
    ids=["empty", "commented", "indented-comment", "no-ignore", "other-vendor"],
)
async def test_modemmanager_active_without_rule_fails(tmp_path: Path, content: str) -> None:
    dirs = rule_dirs(tmp_path, **{"70_x.rules": content})
    check = await diagnose(tmp_path, dirs, active=True)
    assert (
        line(check)
        == "✘ ekran USB: ModemManager: ModemManager może sondować płytkę: brak reguły udev (docs/setup.md)"
    )


async def test_modemmanager_ignores_files_without_rules_suffix(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path, **{"70_x.txt": RULE})
    assert not (await diagnose(tmp_path, dirs, active=True)).ok


async def test_modemmanager_unreadable_rule_file_is_skipped(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path)
    (dirs[0] / "70-dir.rules").mkdir()  # a directory instead of a file: read error
    (dirs[0] / "71-ok.rules").write_text(RULE + "\n", encoding="utf-8")
    assert (await diagnose(tmp_path, dirs, active=True)).ok


async def test_modemmanager_defaults_are_guarded(tmp_path: Path) -> None:
    """Guard from conftest: the default command and rule directories do not reach the system."""
    ports = LinuxSerialPorts()
    assert ports.modemmanager_command == ("/nonexistent/zerknij-systemctl",)
    assert all(tmp_path in directory.parents for directory in ports.rule_dirs)
    assert lines(await ports.diagnose()) == ["✔ ekran USB: ModemManager: nieaktywny"]


def test_modemmanager_real_defaults() -> None:
    assert serial.MODEMMANAGER_COMMAND == ("systemctl", "is-active", "ModemManager")
    assert Path("/etc/udev/rules.d") in serial.UDEV_RULE_DIRS


def test_modemmanager_active_uses_command_output(tmp_path: Path) -> None:
    script = tmp_path / "fake-systemctl"
    script.write_text('#!/bin/sh\necho "$*" > "$0.args"\necho active\n', encoding="utf-8")
    script.chmod(0o700)
    assert serial.modemmanager_active((str(script), "is-active", "ModemManager"))
    assert (tmp_path / "fake-systemctl.args").read_text(
        encoding="utf-8"
    ).strip() == "is-active ModemManager"
    script.write_text("#!/bin/sh\necho inactive\nexit 3\n", encoding="utf-8")
    assert not serial.modemmanager_active((str(script), "is-active", "ModemManager"))
    assert not serial.modemmanager_active(("/nonexistent/systemctl",))


async def test_diagnose_does_not_block_the_loop(tmp_path: Path) -> None:
    script = tmp_path / "slow-systemctl"
    script.write_text("#!/bin/sh\nsleep 0.6; echo active\n", encoding="utf-8")
    script.chmod(0o700)
    ports = LinuxSerialPorts(
        rule_dirs=tuple(rule_dirs(tmp_path, **{"70_zerknij_esp.rules": RULE})),
        modemmanager_command=(str(script), "is-active", "ModemManager"),
    )
    [check], gap = await run_with_loop_gap(ports.diagnose())
    assert check.code == "check.udev_rule_present"
    assert gap < 0.3
