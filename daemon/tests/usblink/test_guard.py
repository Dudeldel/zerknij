"""Guard from `conftest.py`: tests touch neither real ports nor the real sysfs."""

import shutil
from pathlib import Path
from typing import Any

import pytest

from tests.helpers.checks import stub_check
from tests.helpers.doctor_lines import lines
from tests.helpers.serial import pty_pair
from tests.test_app import make_daemon
from zerknij import doctor
from zerknij.core.checks import Check
from zerknij.modules.claude import checks as claude_checks
from zerknij.platform import current_platform
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux.serial import LinuxSerialPorts, SerialPort

pytestmark = pytest.mark.linux_only


def assert_guarded(ports: object, tmp_path: Path) -> None:
    """Empty test directories instead of `/sys` and `/dev`, no real ModemManager or udev."""
    assert isinstance(ports, LinuxSerialPorts)
    assert ports.sysfs_root != Path("/sys")
    assert ports.dev_root != Path("/dev")
    assert ports.sysfs_root.is_dir() and not any(ports.sysfs_root.iterdir())
    assert ports.dev_root.is_dir() and not any(ports.dev_root.iterdir())
    assert tmp_path in ports.sysfs_root.parents
    assert tmp_path in ports.dev_root.parents
    assert ports.modemmanager_command == ("/nonexistent/zerknij-systemctl",)
    assert all(tmp_path in directory.parents for directory in ports.rule_dirs)
    assert ports.candidates() == []


def test_default_serial_ports_point_to_empty_test_dirs(tmp_path: Path) -> None:
    assert_guarded(LinuxSerialPorts(), tmp_path)


def test_default_platforms_use_guarded_serial_ports(tmp_path: Path) -> None:
    assert_guarded(linux_platform().serial, tmp_path)
    assert_guarded(current_platform().serial, tmp_path)


def test_make_daemon_uses_guarded_serial_ports(private_bus: str, tmp_path: Path) -> None:
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    assert_guarded(daemon.platform.serial, tmp_path)
    assert daemon.usb_link is not None
    assert daemon.usb_link.serial is daemon.platform.serial


async def test_doctor_default_platform_uses_guarded_serial_ports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[LinuxSerialPorts] = []
    original = LinuxSerialPorts.diagnose

    async def recording(self: LinuxSerialPorts) -> list[Check]:
        seen.append(self)
        return await original(self)

    async def fake_check(_config: Any, **_: Any) -> Check:
        return stub_check("fake", True, "fake")

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.yaml").write_text("display_usb:\n  enabled: true\n", encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", "unix:path=/nonexistent/zerknij-guard-system")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(claude_checks, "check_claude_usage", fake_check)
    monkeypatch.setattr(claude_checks, "check_ccusage", fake_check)
    monkeypatch.setattr(LinuxSerialPorts, "diagnose", recording)
    checks = await doctor.run_checks()
    assert len(seen) == 1
    assert_guarded(seen[0], tmp_path)
    assert "✔ ekran USB: ModemManager: nieaktywny" in lines(checks)


@pytest.mark.parametrize("path", ["/dev/ttyACM0", "/dev/ttyUSB3", "/dev/../dev/ttyACM1"])
async def test_real_serial_port_fails_the_test(path: str, serial_guard: list[str]) -> None:
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        await SerialPort.open(Path(path))
    serial_guard.clear()  # the guard error is expected here


@pytest.mark.parametrize("path", ["/dev/ttyACM0", "/dev/ttyUSB3"])
async def test_real_serial_port_through_serial_ports_fails_the_test(
    path: str, serial_guard: list[str]
) -> None:
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        await LinuxSerialPorts().open(Path(path))
    serial_guard.clear()


async def test_symlink_to_real_port_fails_the_test(tmp_path: Path, serial_guard: list[str]) -> None:
    link = tmp_path / "ttyACM0"
    link.symlink_to("/dev/ttyACM0")
    with pytest.raises(pytest.fail.Exception, match="zerknij-test-guard"):
        await SerialPort.open(link)
    serial_guard.clear()


async def test_guard_failure_survives_broad_except(serial_guard: list[str]) -> None:
    """The daemon code catches `Exception`; the guard error still reaches the test."""
    caught = False
    try:
        try:
            await SerialPort.open(Path("/dev/ttyACM0"))
        except Exception:
            caught = True
    except pytest.fail.Exception:
        pass
    assert not caught
    assert serial_guard == ["/dev/ttyACM0"]  # the guard would report an error at test end
    serial_guard.clear()


async def test_pseudo_terminals_pass_the_guard() -> None:
    with pty_pair() as pair:
        port = await SerialPort.open(pair.path)
        port.close()
