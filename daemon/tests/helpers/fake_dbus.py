"""Atrapy logind i GNOME ScreenSaver na prywatnej szynie DBus (spec §15, Załącznik A)."""

import asyncio
import contextlib
import shutil
import subprocess
import tempfile
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated
from xml.sax.saxutils import escape

import pytest
from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.annotations import DBusBool, DBusObjectPath, DBusSignature, DBusStr, DBusUInt32
from dbus_fast.constants import PropertyAccess
from dbus_fast.service import ServiceInterface, dbus_method, dbus_property, dbus_signal

from deskstation.integrations.dbus_util import wait_disconnected

UID = 1000
SESSION_PATH = "/org/freedesktop/login1/session/_32"
SessionRow = tuple[str, int, str, str, str]

# Konfiguracja szyny testowej bez katalogów usług. `dbus-daemon --session` czyta standardowe
# katalogi (/usr/share/dbus-1/services), więc wywołanie nazwy bez właściciela uruchamiało prawdziwe
# usługi pulpitu (np. `gjs …/org.gnome.ScreenSaver`, a ta `gvfsd`). Bez nich szyna od razu
# odpowiada błędem ServiceUnknown.
BUS_CONFIG = """\
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:tmpdir={tmpdir}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""


class FakeManager(ServiceInterface):
    def __init__(self, sessions: list[SessionRow]) -> None:
        super().__init__("org.freedesktop.login1.Manager")
        self._sessions = sessions
        self._preparing_for_sleep = False
        self._preparing_for_shutdown = False
        self.get_user_calls = 0

    @dbus_method()
    def GetUser(self, uid: DBusUInt32) -> DBusObjectPath:
        self.get_user_calls += 1
        return f"/org/freedesktop/login1/user/_{uid}"

    @dbus_method()
    def ListSessions(self) -> Annotated[list[SessionRow], DBusSignature("a(susso)")]:
        return self._sessions

    @dbus_property(access=PropertyAccess.READ)
    def PreparingForSleep(self) -> DBusBool:
        return self._preparing_for_sleep

    @dbus_property(access=PropertyAccess.READ)
    def PreparingForShutdown(self) -> DBusBool:
        return self._preparing_for_shutdown

    @dbus_signal()
    def PrepareForSleep(self, start: bool) -> DBusBool:
        self._preparing_for_sleep = start
        return start

    @dbus_signal()
    def PrepareForShutdown(self, start: bool) -> DBusBool:
        self._preparing_for_shutdown = start
        return start

    @dbus_signal()
    def SessionRemoved(
        self, session_id: str, path: str
    ) -> Annotated[tuple[str, str], DBusSignature("so")]:
        return (session_id, path)

    def set_preparing_for_sleep(self, start: bool) -> None:
        """Zmienia właściwość bez sygnału (sygnał pominięty przez daemona)."""
        self._preparing_for_sleep = start


class FakeUser(ServiceInterface):
    def __init__(self, display: tuple[str, str]) -> None:
        super().__init__("org.freedesktop.login1.User")
        self._display = display

    @dbus_property(access=PropertyAccess.READ)
    def Display(self) -> Annotated[tuple[str, str], DBusSignature("(so)")]:
        return self._display

    def set_display(self, display: tuple[str, str]) -> None:
        self._display = display


class FakeSession(ServiceInterface):
    def __init__(self) -> None:
        super().__init__("org.freedesktop.login1.Session")
        self._locked = False
        self.lock_calls = 0

    @dbus_method()
    def Lock(self) -> None:
        self.lock_calls += 1

    @property
    def locked(self) -> bool:
        return self._locked

    @dbus_property(access=PropertyAccess.READ)
    def LockedHint(self) -> DBusBool:
        return self._locked

    @dbus_property(access=PropertyAccess.READ)
    def Type(self) -> DBusStr:
        return "wayland"

    @dbus_property(access=PropertyAccess.READ)
    def Class(self) -> DBusStr:
        return "user"

    @dbus_property(access=PropertyAccess.READ)
    def Active(self) -> DBusBool:
        return True

    def set_locked(self, locked: bool, *, emit: bool = True) -> None:
        self._locked = locked
        if emit:
            self.emit_properties_changed({"LockedHint": locked})


class FakeScreenSaver(ServiceInterface):
    def __init__(self) -> None:
        super().__init__("org.gnome.ScreenSaver")
        self._active = False

    @property
    def active(self) -> bool:
        return self._active

    @dbus_method()
    def GetActive(self) -> DBusBool:
        return self._active

    @dbus_signal()
    def ActiveChanged(self) -> DBusBool:
        return self._active

    def set_active(self, active: bool, *, emit: bool = True) -> None:
        self._active = active
        if emit:
            self.ActiveChanged()


class ReplyGate:
    """Spóźniona usługa: po `hold()` odpowiedź niesie wartość z chwili wywołania, a wychodzi
    dopiero po `release()` (albo wcale, gdy usługa „wisi” do końca testu)."""

    def __init__(self) -> None:
        self.held = False
        self.calls = 0  # wywołania odebrane przy wstrzymanej bramce
        self.arrived = asyncio.Event()
        self._released = asyncio.Event()
        self._replies: set[asyncio.Task[None]] = set()

    def hold(self) -> None:
        self.held = True
        self.arrived.clear()
        self._released.clear()

    def release(self) -> None:
        self.held = False
        self._released.set()

    def defer(self, bus: MessageBus, reply: Message) -> None:
        self.calls += 1
        self.arrived.set()
        task = asyncio.create_task(self._send_when_released(bus, reply))
        self._replies.add(task)
        task.add_done_callback(self._replies.discard)

    async def _send_when_released(self, bus: MessageBus, reply: Message) -> None:
        await self._released.wait()
        if bus.connected:
            await bus.send(reply)

    def cancel(self) -> None:
        for task in self._replies:
            task.cancel()


def _is_call(msg: Message, path: str, interface: str, member: str) -> bool:
    return (
        msg.message_type == MessageType.METHOD_CALL
        and msg.path == path
        and msg.interface == interface
        and msg.member == member
    )


@dataclass
class FakeDesktop:
    bus: MessageBus
    manager: FakeManager | None
    session: FakeSession | None
    screensaver: FakeScreenSaver | None
    user: FakeUser | None = None
    locked_hint_gate: ReplyGate = field(default_factory=ReplyGate)
    get_active_gate: ReplyGate = field(default_factory=ReplyGate)

    def intercept(self, msg: Message) -> bool:
        """Kieruje odczyty `LockedHint` i `GetActive` do bramki, gdy jest wstrzymana."""
        if (
            self.session is not None
            and self.locked_hint_gate.held
            and _is_call(msg, SESSION_PATH, "org.freedesktop.DBus.Properties", "Get")
            and msg.body == ["org.freedesktop.login1.Session", "LockedHint"]
        ):
            value = Variant("b", self.session.locked)
            self.locked_hint_gate.defer(self.bus, Message.new_method_return(msg, "v", [value]))
            return True
        if (
            self.screensaver is not None
            and self.get_active_gate.held
            and _is_call(msg, "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver", "GetActive")
        ):
            reply = Message.new_method_return(msg, "b", [self.screensaver.active])
            self.get_active_gate.defer(self.bus, reply)
            return True
        return False

    async def close(self) -> None:
        """Rozłącza atrapę i odbiera wynik rozłączenia (bez „Future exception was never
        retrieved” po zatrzymaniu dbus-daemon)."""
        self.locked_hint_gate.cancel()
        self.get_active_gate.cancel()
        if self.bus.connected:
            self.bus.disconnect()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(wait_disconnected(self.bus), 1.0)


_DESKTOPS: dict[str, list[FakeDesktop]] = {}


async def export_desktop(
    address: str,
    *,
    with_logind: bool = True,
    with_gnome: bool = True,
    display: tuple[str, str] = ("2", SESSION_PATH),
    sessions: list[SessionRow] | None = None,
) -> FakeDesktop:
    bus = await MessageBus(bus_address=address).connect()
    desktop = FakeDesktop(bus=bus, manager=None, session=None, screensaver=None)
    _DESKTOPS.setdefault(address, []).append(desktop)  # rozłączana przy zamykaniu szyny
    bus.add_message_handler(desktop.intercept)
    if with_logind:
        desktop.manager = FakeManager(sessions or [])
        desktop.session = FakeSession()
        desktop.user = FakeUser(display)
        bus.export("/org/freedesktop/login1", desktop.manager)
        bus.export(f"/org/freedesktop/login1/user/_{UID}", desktop.user)
        bus.export(SESSION_PATH, desktop.session)
        await bus.request_name("org.freedesktop.login1")
    if with_gnome:
        desktop.screensaver = FakeScreenSaver()
        bus.export("/org/gnome/ScreenSaver", desktop.screensaver)
        await bus.request_name("org.gnome.ScreenSaver")
    return desktop


@dataclass
class PrivateBus:
    address: str
    process: subprocess.Popen[str]

    def kill(self) -> None:
        """Zatrzymuje dbus-daemon; wszystkie połączenia z tą szyną zostają zerwane."""
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=5)
        if self.process.stdout is not None:
            self.process.stdout.close()


@contextlib.asynccontextmanager
async def start_private_bus() -> AsyncIterator[PrivateBus]:
    if shutil.which("dbus-daemon") is None:
        pytest.skip("brak dbus-daemon")
    with tempfile.TemporaryDirectory(prefix="deskstation-dbus-") as tmpdir:
        config = Path(tmpdir) / "bus.conf"
        config.write_text(BUS_CONFIG.format(tmpdir=escape(tmpdir)), encoding="utf-8")
        process = subprocess.Popen(
            ["dbus-daemon", f"--config-file={config}", "--nofork", "--print-address=1"],
            stdout=subprocess.PIPE,
            text=True,
        )
        assert process.stdout is not None
        bus = PrivateBus((await asyncio.to_thread(process.stdout.readline)).strip(), process)
        try:
            if not bus.address:
                raise RuntimeError(f"dbus-daemon nie podał adresu (kod {process.poll()})")
            yield bus
        finally:
            for desktop in _DESKTOPS.pop(bus.address, []):
                await desktop.close()
            bus.kill()


@pytest.fixture
async def private_bus() -> AsyncIterator[str]:
    """Adres prywatnej szyny DBus; w testach służy jako szyna systemowa i szyna sesji naraz."""
    async with start_private_bus() as bus:
        yield bus.address
