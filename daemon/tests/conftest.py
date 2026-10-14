import fnmatch
import functools
import os
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.helpers.fake_dbus import private_bus
from tests.helpers.fake_mpris import players
from tests.helpers.fake_sysstats import minimal_tree
from zerknij import doctor
from zerknij.platform import linux as linux_platform_module
from zerknij.platform.linux.stats import LinuxSystemStats
from zerknij.usblink import port as usb_port
from zerknij.usblink import scan as usb_scan

__all__ = ["players", "private_bus"]

# Variables that point the daemon's paths somewhere other than under `HOME`.
_PATH_OVERRIDES = (
    "XDG_CONFIG_HOME",
    "XDG_STATE_HOME",
    "ZERKNIJ_CONFIG_DIR",
    "ZERKNIJ_STATE_DIR",
)

# Desktop programs a test must not really launch (M7): a guard stands in for them.
_GUARDED_PROGRAMS = ("systemd-run", "systemctl", "gnome-terminal", "pactl", "pgrep")
_GUARD_SCRIPT = '#!/bin/sh\necho "zerknij-test-guard: $0" >&2\nexit 97\n'
_NO_SESSION_BUS = "unix:path=/nonexistent/zerknij-test-session-bus"


@pytest.fixture(autouse=True)
def isolated_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No test touches the real home directory.

    Secrets live under `~/.config/zerknij/`, and `~/.claude/settings.json` is the file the
    user works in every day. So `HOME` and `CLAUDE_CONFIG_DIR` point to `tmp_path`,
    and the XDG and `ZERKNIJ_*` variables are removed. A test that sets them itself
    (`monkeypatch.setenv`) runs after this fixture and can still do so.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    for name in _PATH_OVERRIDES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def desktop_guard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No test touches the real desktop programs or the user's session bus.

    First, `PATH` gets a directory with fakes of `systemd-run`, `systemctl`, `gnome-terminal`,
    `pactl` and `pgrep` (exit code 97 and a message on stderr), and `DBUS_SESSION_BUS_ADDRESS`
    points to a nonexistent socket. A test that needs one of these programs supplies its own fake through a
    module constant or a parameter, never the real program.
    """
    guard_dir = tmp_path / "guard-bin"
    guard_dir.mkdir()
    for name in _GUARDED_PROGRAMS:
        script = guard_dir / name
        script.write_text(_GUARD_SCRIPT, encoding="utf-8")
        script.chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([str(guard_dir), os.environ.get("PATH", "")]))
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", _NO_SESSION_BUS)


# Real serial ports a test must not open (task D3): device names and major numbers
# (166: cdc_acm, `ttyACM*`; 188: usb-serial, `ttyUSB*`).
_REAL_SERIAL_PATTERNS = ("/dev/ttyACM*", "/dev/ttyUSB*")
_REAL_SERIAL_MAJORS = (166, 188)


def _is_real_serial_port(path: Path) -> bool:
    for candidate in (os.path.abspath(path), os.path.realpath(path)):
        if any(fnmatch.fnmatchcase(candidate, pattern) for pattern in _REAL_SERIAL_PATTERNS):
            return True
    try:
        info = os.stat(path)
    except OSError:
        return False
    return stat.S_ISCHR(info.st_mode) and os.major(info.st_rdev) in _REAL_SERIAL_MAJORS


@pytest.fixture(autouse=True)
def serial_guard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[list[str]]:
    """No test touches a real serial port or the real `/sys/class/tty`.

    `scan.SYSFS_ROOT` and `scan.DEV_ROOT` point to empty directories in `tmp_path`, so
    `find_candidates()` without arguments finds nothing. `SerialPort.open` on a path under
    `/dev/ttyACM*` or `/dev/ttyUSB*` (also through a symlink) or on a cdc_acm or usb-serial
    character device fails the test: right away through `pytest.fail` (which `except Exception`
    does not catch), or, if the open happened in a background task, at the end of the test.
    Pseudo-terminals from `/dev/pts` pass. The fixture's value is the list of blocked paths;
    the guard test clears it.
    """
    sysfs_root = tmp_path / "guard-sysfs"
    dev_root = tmp_path / "guard-dev"
    sysfs_root.mkdir()
    dev_root.mkdir()
    monkeypatch.setattr(usb_scan, "SYSFS_ROOT", sysfs_root)
    monkeypatch.setattr(usb_scan, "DEV_ROOT", dev_root)

    violations: list[str] = []
    original_open = usb_port.SerialPort.open.__func__

    async def guarded_open(cls: type[usb_port.SerialPort], path: Path) -> usb_port.SerialPort:
        if _is_real_serial_port(path):
            violations.append(str(path))
            pytest.fail(f"zerknij-test-guard: test opens a real port {path}")
        return await original_open(cls, path)

    monkeypatch.setattr(usb_port.SerialPort, "open", classmethod(guarded_open))
    yield violations
    if violations:
        pytest.fail(f"zerknij-test-guard: test opened real ports: {violations}")


@pytest.fixture(autouse=True)
def modemmanager_guard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`doctor` in tests does not ask the real `systemctl` about ModemManager or read udev rules.

    A test that needs this supplies its own directories and command (parameters or constants).
    """
    rules = tmp_path / "guard-udev-rules"
    rules.mkdir()
    monkeypatch.setattr(doctor, "UDEV_RULE_DIRS", (rules,))
    monkeypatch.setattr(doctor, "MODEMMANAGER_COMMAND", ("/nonexistent/zerknij-systemctl",))


@pytest.fixture(autouse=True)
def sysstats_guard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No test reads the real `/proc` or `/sys` (computer stats).

    `linux_platform()` (also the one `make_daemon` uses) builds `LinuxSystemStats` on a minimal
    tree in `tmp_path`. A test that needs a different one builds it via
    `tests/helpers/fake_sysstats.py` and passes the roots to `LinuxSystemStats`.
    """
    proc, sysfs, disk = minimal_tree(tmp_path / "guard-sysstats")
    monkeypatch.setattr(
        linux_platform_module,
        "LinuxSystemStats",
        functools.partial(LinuxSystemStats, proc=proc, sysfs=sysfs, disk_path=disk),
    )
