"""Strażnik z `conftest.py`: testy nie dotykają prawdziwych portów ani prawdziwego sysfs."""

from pathlib import Path

import pytest

from deskstation.usblink import scan
from deskstation.usblink.port import SerialPort
from tests.helpers.serial import pty_pair


def test_scan_roots_point_to_empty_test_dirs(tmp_path: Path) -> None:
    assert scan.SYSFS_ROOT != Path("/sys")
    assert scan.DEV_ROOT != Path("/dev")
    assert scan.SYSFS_ROOT.is_dir() and not any(scan.SYSFS_ROOT.iterdir())
    assert scan.DEV_ROOT.is_dir() and not any(scan.DEV_ROOT.iterdir())
    assert tmp_path in scan.SYSFS_ROOT.parents


@pytest.mark.parametrize("path", ["/dev/ttyACM0", "/dev/ttyUSB3", "/dev/../dev/ttyACM1"])
async def test_real_serial_port_fails_the_test(path: str, serial_guard: list[str]) -> None:
    with pytest.raises(pytest.fail.Exception, match="deskstation-test-guard"):
        await SerialPort.open(Path(path))
    serial_guard.clear()  # tutaj błąd strażnika jest oczekiwany


async def test_symlink_to_real_port_fails_the_test(tmp_path: Path, serial_guard: list[str]) -> None:
    link = tmp_path / "ttyACM0"
    link.symlink_to("/dev/ttyACM0")
    with pytest.raises(pytest.fail.Exception, match="deskstation-test-guard"):
        await SerialPort.open(link)
    serial_guard.clear()


async def test_guard_failure_survives_broad_except(serial_guard: list[str]) -> None:
    """Kod daemona łapie `Exception`; błąd strażnika i tak dochodzi do testu."""
    caught = False
    try:
        try:
            await SerialPort.open(Path("/dev/ttyACM0"))
        except Exception:
            caught = True
    except pytest.fail.Exception:
        pass
    assert not caught
    assert serial_guard == ["/dev/ttyACM0"]  # przy końcu testu strażnik zgłosiłby błąd
    serial_guard.clear()


async def test_pseudo_terminals_pass_the_guard() -> None:
    with pty_pair() as pair:
        port = await SerialPort.open(pair.path)
        port.close()
