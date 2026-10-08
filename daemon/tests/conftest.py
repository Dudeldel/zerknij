import fnmatch
import os
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest

from deskstation import doctor
from deskstation.integrations import sysstats
from deskstation.usblink import port as usb_port
from deskstation.usblink import scan as usb_scan
from tests.helpers.fake_dbus import private_bus
from tests.helpers.fake_mpris import players
from tests.helpers.fake_sysstats import minimal_tree

__all__ = ["players", "private_bus"]

# Zmienne, które przestawiają ścieżki daemona na inne niż pod `HOME`.
_PATH_OVERRIDES = (
    "XDG_CONFIG_HOME",
    "XDG_STATE_HOME",
    "DESKSTATION_CONFIG_DIR",
    "DESKSTATION_STATE_DIR",
)

# Programy pulpitu, których test nie może uruchomić naprawdę (M7): zamiast nich strażnik.
_GUARDED_PROGRAMS = ("systemd-run", "gnome-terminal", "pactl", "pgrep")
_GUARD_SCRIPT = '#!/bin/sh\necho "deskstation-test-guard: $0" >&2\nexit 97\n'
_NO_SESSION_BUS = "unix:path=/nonexistent/deskstation-test-session-bus"


@pytest.fixture(autouse=True)
def isolated_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Żaden test nie dotyka prawdziwego katalogu domowego.

    Pod `~/.config/deskstation/` leżą sekrety, a `~/.claude/settings.json` to plik, w którym
    użytkownik pracuje na co dzień. Dlatego `HOME` i `CLAUDE_CONFIG_DIR` wskazują na `tmp_path`,
    a zmienne XDG i `DESKSTATION_*` są usunięte. Test, który ustawia je sam (`monkeypatch.setenv`),
    działa po tym fixture'ze i dalej może to robić.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    for name in _PATH_OVERRIDES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def desktop_guard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Żaden test nie dotyka prawdziwych programów pulpitu ani szyny sesji użytkownika.

    Na początek `PATH` trafia katalog z atrapami `systemd-run`, `gnome-terminal`, `pactl` i
    `pgrep` (kod 97 i komunikat na stderr), a `DBUS_SESSION_BUS_ADDRESS` wskazuje nieistniejące
    gniazdo. Test, który potrzebuje któregoś z tych programów, podaje własną atrapę przez stałą
    modułu albo parametr, nigdy prawdziwy program.
    """
    guard_dir = tmp_path / "guard-bin"
    guard_dir.mkdir()
    for name in _GUARDED_PROGRAMS:
        script = guard_dir / name
        script.write_text(_GUARD_SCRIPT, encoding="utf-8")
        script.chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([str(guard_dir), os.environ.get("PATH", "")]))
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", _NO_SESSION_BUS)


# Prawdziwe porty szeregowe, których test nie może otworzyć (zadanie D3): nazwy i numery główne
# urządzeń (166: cdc_acm, `ttyACM*`; 188: usb-serial, `ttyUSB*`).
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
    """Żaden test nie dotyka prawdziwego portu szeregowego ani prawdziwego `/sys/class/tty`.

    `scan.SYSFS_ROOT` i `scan.DEV_ROOT` wskazują puste katalogi w `tmp_path`, więc
    `find_candidates()` bez argumentów nic nie znajduje. `SerialPort.open` ścieżki pod
    `/dev/ttyACM*` albo `/dev/ttyUSB*` (także przez dowiązanie) albo urządzenia znakowego
    cdc_acm lub usb-serial kończy test błędem: od razu przez `pytest.fail` (którego nie łapie
    `except Exception`), a gdyby otwarcie było w zadaniu w tle, przy końcu testu. Pseudo-terminale
    z `/dev/pts` przechodzą. Wartość fixture'a to lista zablokowanych ścieżek; test strażnika ją
    czyści.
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
            pytest.fail(f"deskstation-test-guard: test otwiera prawdziwy port {path}")
        return await original_open(cls, path)

    monkeypatch.setattr(usb_port.SerialPort, "open", classmethod(guarded_open))
    yield violations
    if violations:
        pytest.fail(f"deskstation-test-guard: test otwierał prawdziwe porty: {violations}")


@pytest.fixture(autouse=True)
def modemmanager_guard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`doctor` w testach nie pyta prawdziwego `systemctl` o ModemManagera ani nie czyta reguł udev.

    Test, który tego potrzebuje, podaje własne katalogi i polecenie (parametry albo stałe modułu).
    """
    rules = tmp_path / "guard-udev-rules"
    rules.mkdir()
    monkeypatch.setattr(doctor, "UDEV_RULE_DIRS", (rules,))
    monkeypatch.setattr(doctor, "MODEMMANAGER_COMMAND", ("/nonexistent/deskstation-systemctl",))


@pytest.fixture(autouse=True)
def sysstats_guard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Żaden test nie czyta prawdziwego `/proc` ani `/sys` (statystyki komputera).

    `sysstats.PROC`, `SYSFS` i `DISK_PATH` wskazują minimalne drzewo w `tmp_path`. Test, który
    potrzebuje innego, buduje je przez `tests/helpers/fake_sysstats.py` i podmienia stałe.
    """
    proc, sysfs, disk = minimal_tree(tmp_path / "guard-sysstats")
    monkeypatch.setattr(sysstats, "PROC", proc)
    monkeypatch.setattr(sysstats, "SYSFS", sysfs)
    monkeypatch.setattr(sysstats, "DISK_PATH", disk)
