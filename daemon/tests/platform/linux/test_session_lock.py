"""`LinuxSessionLock` parts outside the `session` source: doctor diagnosis and platform wiring.

Detection and locking on the private bus are covered through `SessionSource` in
`tests/sources/test_session_dbus.py` and `tests/sources/test_session_lock.py`.
"""

import os
import socket
import tempfile
from collections.abc import Iterator

import pytest

from tests.helpers.doctor_lines import line, lines
from tests.helpers.fake_dbus import SESSION_PATH, UID, export_desktop
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux.session_lock import LinuxSessionLock
from zerknij.platform.session_lock import SessionLock

pytestmark = pytest.mark.linux_only


@pytest.fixture
def silent_socket() -> Iterator[tuple[socket.socket, str]]:
    """A unix socket that accepts a connection (`listen` queue) and never answers."""
    with tempfile.TemporaryDirectory(prefix="ds-doctor-") as tmpdir:
        path = os.path.join(tmpdir, "bus")
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(path)
            sock.listen(8)
            yield sock, path


def test_linux_platform_has_session_lock() -> None:
    lock: SessionLock | None = linux_platform().session_lock
    assert isinstance(lock, LinuxSessionLock)


async def test_linux_platform_passes_uid_and_buses_to_session_lock(private_bus: str) -> None:
    desktop = await export_desktop(private_bus)
    platform = linux_platform(
        uid=UID, system_bus_address=private_bus, session_bus_address=private_bus
    )
    assert platform.session_lock is not None
    await platform.session_lock.lock()
    assert desktop.session is not None
    assert desktop.session.lock_calls == 1


async def test_diagnosis_reads_fake_desktop(
    private_bus: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", private_bus)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    await export_desktop(private_bus)
    assert lines(await LinuxSessionLock(uid=UID).diagnose()) == [
        f"✔ blokada: logind: sesja {SESSION_PATH}, LockedHint=False",
        "✔ blokada: GNOME ScreenSaver: GetActive=False",
    ]


async def test_diagnosis_without_graphical_session_fails(
    private_bus: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", private_bus)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    await export_desktop(private_bus, display=("", "/"), sessions=[])
    logind_check, gnome_check = await LinuxSessionLock(uid=UID).diagnose()
    assert line(logind_check) == "✘ blokada: logind: nie znaleziono sesji graficznej użytkownika"
    assert line(gnome_check) == "✔ blokada: GNOME ScreenSaver: GetActive=False"


async def test_diagnosis_without_services_fails(
    private_bus: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", private_bus)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    logind_check, gnome_check = await LinuxSessionLock(uid=UID).diagnose()
    assert not logind_check.ok and "ServiceUnknown" in line(logind_check)
    assert not gnome_check.ok and "ServiceUnknown" in line(gnome_check)


async def test_unresponsive_bus_does_not_hang_diagnosis(
    silent_socket: tuple[socket.socket, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _sock, path = silent_socket
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", f"unix:path={path}")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={path}")
    assert lines(await LinuxSessionLock(uid=UID, call_timeout_s=0.2).diagnose()) == [
        "✘ blokada: logind: szyna systemowa nie odpowiada w 0.2 s",
        "✘ blokada: GNOME ScreenSaver: szyna sesji nie odpowiada w 0.2 s",
    ]
