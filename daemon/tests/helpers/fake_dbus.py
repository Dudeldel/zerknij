"""Stand-ins for logind, GNOME ScreenSaver, notification server and Discord on a private bus.

Spec §15, Appendix A; notification server and Discord stand-in: Discord task D2.
"""

import asyncio
import contextlib
import json
import shutil
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any
from xml.sax.saxutils import escape

import pytest
from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.annotations import (
    DBusBool,
    DBusInt32,
    DBusObjectPath,
    DBusSignature,
    DBusStr,
    DBusUInt32,
)
from dbus_fast.constants import PropertyAccess
from dbus_fast.service import ServiceInterface, dbus_method, dbus_property, dbus_signal

from zerknij.integrations.dbus_util import wait_disconnected

UID = 1000
SESSION_PATH = "/org/freedesktop/login1/session/_32"
SessionRow = tuple[str, int, str, str, str]

# Test bus configuration without service directories. `dbus-daemon --session` reads the standard
# directories (/usr/share/dbus-1/services), so calling a name with no owner launched real
# desktop services (e.g. `gjs …/org.gnome.ScreenSaver`, which started `gvfsd`). Without them
# the bus immediately answers with ServiceUnknown.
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
    <allow own="*"/>{extra}
  </policy>
</busconfig>
"""
# Appended to the bus policy with `deny_monitor=True`: the bus refuses `BecomeMonitor`
# (AccessDenied).
DENY_MONITOR = (
    '\n    <deny send_destination="org.freedesktop.DBus"'
    ' send_interface="org.freedesktop.DBus.Monitoring" send_member="BecomeMonitor"/>'
)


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
        """Changes a property without a signal (signal skipped by the daemon)."""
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
    """Late service: after `hold()` the reply carries the value from the time of the call, and is
    delivered only after `release()` (or never, if the service "hangs" until the test ends)."""

    def __init__(self) -> None:
        self.held = False
        self.calls = 0  # calls received while the gate is held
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
        """Routes `LockedHint` and `GetActive` reads to the gate while it is held."""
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
        """Disconnects the stand-in and collects the result (no "Future exception was never
        retrieved" after dbus-daemon stops)."""
        self.locked_hint_gate.cancel()
        self.get_active_gate.cancel()
        if self.bus.connected:
            self.bus.disconnect()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(wait_disconnected(self.bus), 1.0)


_DESKTOPS: dict[str, list[FakeDesktop]] = {}
# Connections of other stand-ins (e.g. the notification server), disconnected when the bus closes.
_CONNECTIONS: dict[str, list[MessageBus]] = {}


async def _close_connection(bus: MessageBus) -> None:
    if bus.connected:
        bus.disconnect()
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(wait_disconnected(bus), 1.0)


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
    _DESKTOPS.setdefault(address, []).append(desktop)  # disconnected when the bus closes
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
        """Stops dbus-daemon; all connections to this bus are broken."""
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=5)
        if self.process.stdout is not None:
            self.process.stdout.close()


@contextlib.asynccontextmanager
async def start_private_bus(*, deny_monitor: bool = False) -> AsyncIterator[PrivateBus]:
    if shutil.which("dbus-daemon") is None:
        pytest.skip("dbus-daemon not available")
    with tempfile.TemporaryDirectory(prefix="zerknij-dbus-") as tmpdir:
        config = Path(tmpdir) / "bus.conf"
        extra = DENY_MONITOR if deny_monitor else ""
        config.write_text(BUS_CONFIG.format(tmpdir=escape(tmpdir), extra=extra), encoding="utf-8")
        process = subprocess.Popen(
            ["dbus-daemon", f"--config-file={config}", "--nofork", "--print-address=1"],
            stdout=subprocess.PIPE,
            text=True,
        )
        assert process.stdout is not None
        bus = PrivateBus((await asyncio.to_thread(process.stdout.readline)).strip(), process)
        try:
            if not bus.address:
                raise RuntimeError(f"dbus-daemon did not print an address (code {process.poll()})")
            yield bus
        finally:
            for desktop in _DESKTOPS.pop(bus.address, []):
                await desktop.close()
            for connection in _CONNECTIONS.pop(bus.address, []):
                await _close_connection(connection)
            bus.kill()


@pytest.fixture
async def private_bus() -> AsyncIterator[str]:
    """Address of the private DBus bus; in tests it is both the system bus and the session bus."""
    async with start_private_bus() as bus:
        yield bus.address


# --- notification server and Discord stand-in (Discord task D2) ---

FAKE_DISCORD_APP = Path(__file__).with_name("fake_discord_app.py")
FAKE_APP_TIMEOUT_S = 5.0
FIRST_NOTIFICATION_ID = 1000


class FakeNotifications(ServiceInterface):
    """`org.freedesktop.Notifications`: `Notify` returns `replaces_id` or the next id from 1000."""

    def __init__(self) -> None:
        super().__init__("org.freedesktop.Notifications")
        self._next_id = FIRST_NOTIFICATION_ID
        self.closed: list[int] = []

    @dbus_method()
    def Notify(
        self,
        app_name: DBusStr,
        replaces_id: DBusUInt32,
        app_icon: DBusStr,
        summary: DBusStr,
        body: DBusStr,
        actions: Annotated[list[str], DBusSignature("as")],
        hints: Annotated[dict[str, Variant], DBusSignature("a{sv}")],
        expire_timeout: DBusInt32,
    ) -> DBusUInt32:
        if replaces_id:
            return replaces_id
        notification_id = self._next_id
        self._next_id += 1
        return notification_id

    @dbus_method()
    def CloseNotification(self, notification_id: DBusUInt32) -> None:
        self.closed.append(notification_id)


async def export_notifications(address: str) -> tuple[MessageBus, FakeNotifications]:
    """Notification server named `org.freedesktop.Notifications` (disconnected on bus end)."""
    bus = await MessageBus(bus_address=address).connect()
    _CONNECTIONS.setdefault(address, []).append(bus)
    server = FakeNotifications()
    bus.export("/org/freedesktop/Notifications", server)
    await bus.request_name("org.freedesktop.Notifications")
    return bus, server


class FakeDiscordApp:
    """Discord stand-in in a separate process (`comm` = `Discord`), driven over stdin.

    `async with FakeDiscordApp() as app: await app.start(address)`; leaving the context kills the
    process if it is still running.
    """

    def __init__(self) -> None:
        self._process: asyncio.subprocess.Process | None = None
        self.name = ""
        self.pid = 0

    async def __aenter__(self) -> "FakeDiscordApp":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self._kill()

    async def start(self, address: str) -> None:
        self._process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(FAKE_DISCORD_APP),
            address,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        self.pid = self._process.pid
        self.name = str((await self._read())["name"])

    async def notify(self, summary: str, body: str, replaces_id: int = 0) -> int:
        answer = await self._command(
            {"cmd": "notify", "summary": summary, "body": body, "replaces_id": replaces_id}
        )
        return int(answer["id"])

    async def close(self, notification_id: int) -> None:
        await self._command({"cmd": "close", "id": notification_id})

    async def launcher(self, count: int, visible: bool = True) -> None:
        await self._command({"cmd": "launcher", "count": count, "visible": visible})

    async def stop(self) -> None:
        """Closes the stand-in's connection to the bus and waits for the process to end."""
        process = self._process
        if process is None or process.returncode is not None:
            return
        await self._command({"cmd": "quit"})
        await asyncio.wait_for(process.wait(), FAKE_APP_TIMEOUT_S)

    async def _command(self, command: dict[str, Any]) -> dict[str, Any]:
        process = self._process
        assert process is not None and process.stdin is not None
        process.stdin.write((json.dumps(command) + "\n").encode())
        await process.stdin.drain()
        return await self._read()

    async def _read(self) -> dict[str, Any]:
        process = self._process
        assert process is not None and process.stdout is not None
        line = await asyncio.wait_for(process.stdout.readline(), FAKE_APP_TIMEOUT_S)
        if not line:
            raise RuntimeError(f"Discord stand-in exited (code {process.returncode})")
        answer = json.loads(line)
        assert isinstance(answer, dict)
        return answer

    async def _kill(self) -> None:
        process = self._process
        if process is None:
            return
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
        if process.stdin is not None:
            process.stdin.close()
