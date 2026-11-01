"""`LinuxSerialPorts.access_rule`: whether the udev rule for the board is in place (plan S21).

The rule directories are fixture directories in `tmp_path` (never the real `/etc/udev/rules.d`).
"""

import os
import shlex
from pathlib import Path

import pytest

from tests.platform.linux.test_serial_modemmanager import RULE, rule_dirs
from zerknij.platform.linux import serial
from zerknij.platform.linux.serial import LinuxSerialPorts
from zerknij.platform.serial import AccessRule

pytestmark = pytest.mark.linux_only  # udev rules of the Linux serial ports


COMMAND = (
    f"echo {shlex.quote(RULE)} | sudo tee /etc/udev/rules.d/70-zerknij-esp.rules > /dev/null"
    " && sudo udevadm control --reload-rules && sudo udevadm trigger"
)


def ports(dirs: list[Path]) -> LinuxSerialPorts:
    return LinuxSerialPorts(rule_dirs=tuple(dirs))


def test_the_rule_is_the_documented_line() -> None:
    assert serial.UDEV_RULE == RULE
    assert Path("/etc/udev/rules.d/70-zerknij-esp.rules") == serial.UDEV_RULE_FILE
    docs = Path(__file__).resolve().parents[3] / "docs" / "setup.md"
    assert serial.UDEV_RULE in docs.read_text(encoding="utf-8").splitlines()


def test_present_with_the_rule(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path, **{"70_zerknij_esp.rules": f"# komentarz\n{RULE}\n"})
    assert ports(dirs).access_rule() == AccessRule(present=True, command=COMMAND)


def test_a_rule_from_before_the_rename_counts(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path)
    (dirs[1] / "70-deskstation-esp.rules").write_text(RULE + "\n", encoding="utf-8")
    assert ports(dirs).access_rule() == AccessRule(present=True, command=COMMAND)


@pytest.mark.parametrize(
    "content",
    [
        "",
        f"# {RULE}\n",
        # ModemManager is ignored, but the user gets no access to the port.
        'ATTRS{idVendor}=="303a", ENV{ID_MM_DEVICE_IGNORE}="1"\n',
        'ATTRS{idVendor}=="303a", TAG+="uaccess"\n',
        'ATTRS{idVendor}=="10c4", ENV{ID_MM_DEVICE_IGNORE}="1", TAG+="uaccess"\n',
    ],
)
def test_missing_without_a_full_rule(tmp_path: Path, content: str) -> None:
    dirs = rule_dirs(tmp_path, **{"70_x.rules": content})
    assert ports(dirs).access_rule() == AccessRule(present=False, command=COMMAND)


def test_only_rules_files_count(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path, **{"70_x.txt": RULE})
    (dirs[0] / "71-dir.rules").mkdir()  # unreadable as a file: skipped
    assert ports(dirs).access_rule().present is False  # type: ignore[union-attr]


def test_the_command_runs_the_rule_as_one_shell_word() -> None:
    """The rule holds quotes and braces: the command's first word after `echo` is the rule."""
    words = shlex.split(COMMAND)
    assert words[:2] == ["echo", RULE]
    assert serial.access_rule_command() == COMMAND


def test_defaults_are_guarded(tmp_path: Path) -> None:
    """The conftest guard points the default rule directories into `tmp_path`."""
    found = LinuxSerialPorts().access_rule()
    assert found == AccessRule(present=False, command=COMMAND)


@pytest.mark.parametrize(
    ("name", "present"),
    [
        ("72-zerknij.rules", True),
        # `uaccess` takes effect only in rules before systemd's 73-seat-late.rules.
        ("73-seat-late.rules", False),
        ("73-zz.rules", False),
        ("99-zerknij.rules", False),
    ],
)
def test_uaccess_counts_only_before_seat_late(tmp_path: Path, name: str, present: bool) -> None:
    dirs = rule_dirs(tmp_path)
    (dirs[0] / name).write_text(RULE + "\n", encoding="utf-8")
    assert ports(dirs).access_rule() == AccessRule(present=present, command=COMMAND)


def test_a_rule_masked_by_a_higher_directory_does_not_count(tmp_path: Path) -> None:
    """A same-named file in a directory of higher precedence (e.g. `/etc` over `/usr/lib`)
    replaces the rule: here a link to /dev/null, as `udev` masking is done."""
    dirs = rule_dirs(tmp_path)
    (dirs[1] / "70-zerknij-esp.rules").write_text(RULE + "\n", encoding="utf-8")
    (dirs[0] / "70-zerknij-esp.rules").symlink_to(os.devnull)
    assert ports(dirs).access_rule() == AccessRule(present=False, command=COMMAND)
    # Another name in the lower directory is not masked.
    (dirs[1] / "71-zerknij-esp.rules").write_text(RULE + "\n", encoding="utf-8")
    assert ports(dirs).access_rule() == AccessRule(present=True, command=COMMAND)


def test_a_higher_directory_wins_with_the_rule(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path)
    (dirs[1] / "70-zerknij-esp.rules").write_text("# disabled\n", encoding="utf-8")
    (dirs[0] / "70-zerknij-esp.rules").write_text(RULE + "\n", encoding="utf-8")
    assert ports(dirs).access_rule() == AccessRule(present=True, command=COMMAND)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads files of mode 000")
def test_an_unreadable_rules_file_is_skipped(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path)
    locked = dirs[0] / "70-zerknij-esp.rules"
    locked.write_text(RULE + "\n", encoding="utf-8")
    locked.chmod(0o000)
    try:
        assert ports(dirs).access_rule() == AccessRule(present=False, command=COMMAND)
    finally:
        locked.chmod(0o644)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads directories of mode 000")
def test_an_unreadable_rules_directory_is_skipped(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path, **{"70_zerknij_esp.rules": RULE + "\n"})
    dirs[0].chmod(0o000)
    try:
        assert ports(dirs).access_rule() == AccessRule(present=False, command=COMMAND)
    finally:
        dirs[0].chmod(0o755)
