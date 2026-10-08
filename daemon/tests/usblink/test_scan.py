"""Wyszukiwanie płytki w sysfs (atrapa drzewa w `tmp_path`)."""

from pathlib import Path

import pytest

from deskstation.usblink import scan
from deskstation.usblink.scan import PortCandidate, find_candidates
from tests.helpers.serial import FakeSysfs


def test_constants() -> None:
    assert scan.USB_VID == "303a"
    assert scan.USB_PID == "1001"


def test_only_the_board_is_found(tmp_path: Path) -> None:
    fake = FakeSysfs(tmp_path)
    fake.add_device("ttyACM0", vid="303a", pid="1001", usb_path="1-2", devnum=5)
    fake.add_device("ttyACM1", vid="2341", pid="0043", usb_path="1-3", devnum=6)
    fake.add_device("ttyACM2", vid="303a", pid="1002", usb_path="1-4", devnum=7)
    fake.add_device("ttyACM3", usb_path="1-5", missing=("idProduct",))
    fake.add_device("ttyACM4", usb_path="1-6", missing=("devnum",))
    fake.add_broken_link("ttyACM5")
    # Port, który nie jest ttyACM, jest pomijany nawet z właściwym VID i PID.
    fake.add_device("ttyUSB0", usb_path="1-7")

    found = find_candidates(fake.sysfs_root, fake.dev_root)

    assert [c.path for c in found] == [fake.dev_root / "ttyACM0"]
    assert isinstance(found[0], PortCandidate)


def test_uppercase_and_whitespace_in_ids(tmp_path: Path) -> None:
    fake = FakeSysfs(tmp_path)
    fake.add_device("ttyACM0", vid="303A", pid="1001")
    assert [c.path.name for c in find_candidates(fake.sysfs_root, fake.dev_root)] == ["ttyACM0"]


def test_device_key_changes_with_devnum(tmp_path: Path) -> None:
    fake = FakeSysfs(tmp_path)
    fake.add_device("ttyACM0", usb_path="1-2", devnum=5)
    (first,) = find_candidates(fake.sysfs_root, fake.dev_root)

    fake.set_devnum("1-2", 9)
    (second,) = find_candidates(fake.sysfs_root, fake.dev_root)

    assert first.path == second.path
    assert first.device_key != second.device_key
    assert "1-2" in first.device_key


def test_device_key_differs_between_usb_ports(tmp_path: Path) -> None:
    fake = FakeSysfs(tmp_path)
    fake.add_device("ttyACM0", usb_path="1-2", devnum=5)
    fake.add_device("ttyACM1", usb_path="1-3", devnum=5)
    keys = {c.device_key for c in find_candidates(fake.sysfs_root, fake.dev_root)}
    assert len(keys) == 2


def test_candidates_sorted_by_port_number(tmp_path: Path) -> None:
    fake = FakeSysfs(tmp_path)
    fake.add_device("ttyACM10", usb_path="1-2", devnum=3)
    fake.add_device("ttyACM2", usb_path="1-3", devnum=4)
    names = [c.path.name for c in find_candidates(fake.sysfs_root, fake.dev_root)]
    assert names == ["ttyACM2", "ttyACM10"]


def test_missing_tree_gives_empty_list(tmp_path: Path) -> None:
    assert find_candidates(tmp_path / "nothing", tmp_path / "dev") == []


def test_unreadable_vendor_file_is_skipped(tmp_path: Path) -> None:
    fake = FakeSysfs(tmp_path)
    usb = fake.add_device("ttyACM0")
    (usb / "idVendor").unlink()
    (usb / "idVendor").mkdir()  # IsADirectoryError zamiast pliku
    assert find_candidates(fake.sysfs_root, fake.dev_root) == []


def test_defaults_read_module_roots_at_call_time(tmp_path: Path) -> None:
    """Strażnik z `conftest.py` przestawia `SYSFS_ROOT` i `DEV_ROOT` na puste katalogi."""
    assert tmp_path in scan.SYSFS_ROOT.parents
    assert tmp_path in scan.DEV_ROOT.parents
    assert find_candidates() == []


def test_defaults_follow_patched_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeSysfs(tmp_path / "custom")
    fake.add_device("ttyACM0")
    monkeypatch.setattr(scan, "SYSFS_ROOT", fake.sysfs_root)
    monkeypatch.setattr(scan, "DEV_ROOT", fake.dev_root)
    assert [c.path for c in find_candidates()] == [fake.dev_root / "ttyACM0"]
