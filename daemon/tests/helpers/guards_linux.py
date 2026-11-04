"""Linux test guards: home, desktop programs, session bus, serial ports and `/proc` (autouse).

A pytest plugin (`tests/conftest.py` lists it in `pytest_plugins` on Linux only). The Windows
counterpart is `tests/helpers/guards_windows.py`.
"""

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
from tests.helpers.fake_tray import InertTray
from zerknij.platform import linux as linux_platform_module
from zerknij.platform.linux.serial import LinuxSerialPorts, SerialPort
from zerknij.platform.linux.stats import LinuxSystemStats

__all__ = ["players", "private_bus"]

# Variables that point the daemon's paths somewhere other than under `HOME`.
_PATH_OVERRIDES = (
    "XDG_CONFIG_HOME",
    "XDG_STATE_HOME",
    "ZERKNIJ_CONFIG_DIR",
    "ZERKNIJ_STATE_DIR",
)

# Desktop programs a test must not really launch (M7): a guard stands in for them.
_GUARDED_PROGRAMS = (
    "systemd-run",
    "systemctl",
    "gnome-terminal",
    "pactl",
    "pgrep",
    "codex",
    "loginctl",
)
_GUARD_SCRIPT = '#!/bin/sh\necho "zerknij-test-guard: $0" >&2\nexit 97\n'
_NO_SESSION_BUS = "unix:path=/nonexistent/zerknij-test-session-bus"


@pytest.fixture(autouse=True)
def isolated_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No test touches the real home directory.

    Secrets live under `~/.config/zerknij/`, `~/.claude/settings.json` is the file the user
    works in every day, and `~/.codex` holds Codex's login. So `HOME`, `CLAUDE_CONFIG_DIR` and
    `CODEX_HOME` point to `tmp_path`, and the XDG and `ZERKNIJ_*` variables are removed. A test
    that sets them itself (`monkeypatch.setenv`) runs after this fixture and can still do so.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    for name in _PATH_OVERRIDES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def desktop_guard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No test touches the real desktop programs or the user's session bus.

    First, `PATH` gets a directory with fakes of `systemd-run`, `systemctl`, `gnome-terminal`,
    `pactl`, `pgrep` and `codex` (exit code 97 and a message on stderr), and
    `DBUS_SESSION_BUS_ADDRESS` points to a nonexistent socket. A test that needs one of these
    programs supplies its own fake through a module constant or a parameter, never the real
    program.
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


def _replace_serial_defaults(monkeypatch: pytest.MonkeyPatch, **defaults: object) -> None:
    """Replaces keyword defaults of `LinuxSerialPorts(...)`, also for `linux_platform()`."""
    init = LinuxSerialPorts.__init__
    # A renamed parameter must fail here, not leave the real default in place.
    assert defaults.keys() <= init.__kwdefaults__.keys(), (
        defaults.keys() - init.__kwdefaults__.keys()
    )
    monkeypatch.setattr(init, "__kwdefaults__", {**init.__kwdefaults__, **defaults})


@pytest.fixture(autouse=True)
def serial_guard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[list[str]]:
    """No test touches a real serial port or the real `/sys/class/tty`.

    The default `sysfs_root` and `dev_root` of `LinuxSerialPorts` point to empty directories in
    `tmp_path`, so `LinuxSerialPorts()` (also the one in `linux_platform()` and `make_daemon`)
    finds nothing. `SerialPort.open` (which `LinuxSerialPorts.open` uses) on a path under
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
    _replace_serial_defaults(monkeypatch, sysfs_root=sysfs_root, dev_root=dev_root)

    violations: list[str] = []
    original_open = SerialPort.open.__func__

    async def guarded_open(cls: type[SerialPort], path: Path) -> SerialPort:
        if _is_real_serial_port(path):
            violations.append(str(path))
            pytest.fail(f"zerknij-test-guard: test opens a real port {path}")
        return await original_open(cls, path)

    monkeypatch.setattr(SerialPort, "open", classmethod(guarded_open))
    yield violations
    if violations:
        pytest.fail(f"zerknij-test-guard: test opened real ports: {violations}")


@pytest.fixture(autouse=True)
def modemmanager_guard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`LinuxSerialPorts.diagnose` in tests does not ask the real `systemctl` about ModemManager
    or read the real udev rules.

    A test that needs this passes its own directories and command to `LinuxSerialPorts`.
    """
    rules = tmp_path / "guard-udev-rules"
    rules.mkdir()
    _replace_serial_defaults(
        monkeypatch,
        rule_dirs=(rules,),
        modemmanager_command=("/nonexistent/zerknij-systemctl",),
    )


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


@pytest.fixture(autouse=True)
def tray_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test puts an icon on a session bus through `linux_platform()`.

    `linux_platform()` (also the one `make_daemon` and `doctor` use) builds an inert tray
    (`tests/helpers/fake_tray.py`). A test of the adapter builds `LinuxTray` itself, on a private
    bus.
    """
    monkeypatch.setattr(linux_platform_module, "LinuxTray", InertTray)
