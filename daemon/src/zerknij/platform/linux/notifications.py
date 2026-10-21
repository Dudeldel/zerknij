"""Notification monitor on Linux: the session bus overheard through `BecomeMonitor`.

`LinuxNotificationMonitor.watch` has two connections to the session bus:
- **monitor** (`BecomeMonitor` with `MONITOR_RULES`) listens to `Notify`, `CloseNotification`,
  notification server replies, `LauncherEntry.Update` and `NameOwnerChanged`. The monitor sends
  nothing: the bus disconnects a monitor that sends anything;
- **queries** (`ListNames`, `GetConnectionUnixProcessID`) to name the process behind a connection
  by `/proc/<pid>/comm`.

Summaries, bodies and process names are not logged: logs carry only exception class names.
"""

import sys

assert sys.platform == "linux"

import asyncio
from collections.abc import Callable
from pathlib import Path

import structlog
from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus

from zerknij.platform.linux.dbus import (
    CALL_TIMEOUT_S,
    DBusCallError,
    become_monitor,
    connect,
    connection_pid,
    list_names,
    wait_disconnected,
)
from zerknij.platform.notifications import (
    BUS_ERROR,
    DENIED,
    DISCONNECTED,
    NO_BUS,
    CloseCall,
    LauncherUpdate,
    NameAppeared,
    NameVanished,
    NotificationInput,
    NotificationMonitorError,
    NotifyCall,
    NotifyReply,
)

log = structlog.get_logger(__name__)

NOTIFICATIONS = "org.freedesktop.Notifications"
LAUNCHER_ENTRY = "com.canonical.Unity.LauncherEntry"
PROC = Path("/proc")

NO_BUS_MESSAGE = "DBus: brak szyny sesji"
DISCONNECTED_MESSAGE = "DBus: rozłączono szynę sesji"

MONITOR_RULES: tuple[str, ...] = (
    "type='method_call',interface='org.freedesktop.Notifications',member='Notify'",
    "type='method_call',interface='org.freedesktop.Notifications',member='CloseNotification'",
    "type='method_return',sender='org.freedesktop.Notifications'",
    "type='signal',interface='com.canonical.Unity.LauncherEntry',member='Update'",
    "type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',"
    "member='NameOwnerChanged'",
)

_BUS_NAME = "org.freedesktop.DBus"
_BUS_PATH = "/org/freedesktop/DBus"
_NOTIFY_SIGNATURE = "susssasa{sv}i"
_INTEGER_SIGNATURES = frozenset("ynqiuxt")

MonitorHandler = Callable[[Message], bool | None]


# --- decoding of monitor messages ---


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _launcher_count(properties: dict[object, object]) -> int | None:
    count = properties.get("count")
    if not isinstance(count, Variant) or count.signature not in _INTEGER_SIGNATURES:
        return None
    value: object = count.value
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    visible = properties.get("count-visible")
    if isinstance(visible, Variant) and visible.signature == "b" and visible.value is False:
        return 0
    return max(0, value)


def _decode_call(msg: Message, sender: str) -> NotificationInput | None:
    body = msg.body
    if msg.interface != NOTIFICATIONS:
        return None
    if msg.member == "Notify" and msg.signature == _NOTIFY_SIGNATURE and len(body) == 8:
        replaces_id, summary, text = body[1], body[3], body[4]
        if _is_int(replaces_id) and isinstance(summary, str) and isinstance(text, str):
            return NotifyCall(sender, msg.serial, replaces_id, summary, text)
    elif msg.member == "CloseNotification" and msg.signature == "u" and len(body) == 1:
        if _is_int(body[0]):
            return CloseCall(sender, body[0])
    return None


def _decode_signal(msg: Message, sender: str) -> NotificationInput | None:
    body = msg.body
    if msg.interface == LAUNCHER_ENTRY and msg.member == "Update":
        if msg.signature != "sa{sv}" or len(body) != 2:
            return None
        uri, properties = body
        if not isinstance(uri, str) or not isinstance(properties, dict):
            return None
        count = _launcher_count(properties)
        return None if count is None else LauncherUpdate(sender, uri, count)
    if (
        msg.interface == _BUS_NAME
        and msg.member == "NameOwnerChanged"
        and sender == _BUS_NAME
        and msg.path == _BUS_PATH
        and msg.signature == "sss"
        and len(body) == 3
    ):
        name, old, new = body
        if not (isinstance(name, str) and isinstance(old, str) and isinstance(new, str)):
            return None
        if not name.startswith(":"):
            return None
        if not old and new == name:
            return NameAppeared(name)
        if old == name and not new:
            return NameVanished(name)
    return None


def decode(msg: Message) -> NotificationInput | None:
    """A monitor message as monitor input; everything else (also bad types) is `None`."""
    if msg.message_type is MessageType.METHOD_RETURN:
        if msg.signature == "u" and msg.destination and len(msg.body) == 1 and _is_int(msg.body[0]):
            return NotifyReply(msg.destination, msg.reply_serial, msg.body[0])
        return None
    if not msg.sender:
        return None
    if msg.message_type is MessageType.METHOD_CALL:
        return _decode_call(msg, msg.sender)
    if msg.message_type is MessageType.SIGNAL:
        return _decode_signal(msg, msg.sender)
    return None


# --- processes ---


def read_comm(pid: int, *, proc: Path = PROC) -> str | None:
    """Process name from `<proc>/<pid>/comm` without the trailing `\\n`; `None` if it cannot be
    read.
    """
    try:
        raw = (proc / str(pid) / "comm").read_bytes()
    except OSError:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text.removesuffix("\n")


def monitor_handler(bus: MessageBus, sink: Callable[[Message], None]) -> MonitorHandler:
    """Monitor connection handler (finding 3).

    Lets through (`None`) only replies and errors addressed to the monitor itself (the reply to
    `BecomeMonitor`). Hands every other message to `sink` and returns `True`: otherwise dbus-fast
    would reply to an overheard call, and the bus disconnects a monitor that sends anything.
    """

    def handle(msg: Message) -> bool | None:
        if (
            msg.message_type in (MessageType.METHOD_RETURN, MessageType.ERROR)
            and msg.destination is not None
            and msg.destination == bus.unique_name
        ):
            return None
        sink(msg)
        return True

    return handle


def _no_bus() -> NotificationMonitorError:
    return NotificationMonitorError(NO_BUS_MESSAGE, NO_BUS)


def _disconnected() -> NotificationMonitorError:
    return NotificationMonitorError(DISCONNECTED_MESSAGE, DISCONNECTED)


def _denied(name: str) -> NotificationMonitorError:
    return NotificationMonitorError(f"DBus: odmowa monitora szyny ({name})", DENIED, name)


def _bus_error(name: str) -> NotificationMonitorError:
    return NotificationMonitorError(f"DBus: {name}", BUS_ERROR, name)


class LinuxNotificationMonitor:
    def __init__(
        self,
        *,
        bus_address: str | None = None,
        call_timeout_s: float = CALL_TIMEOUT_S,
        proc: Path = PROC,
    ) -> None:
        self._bus_address = bus_address
        self._timeout_s = call_timeout_s
        self._proc = proc
        self._watching = False
        self._monitor: MessageBus | None = None
        self._queries: MessageBus | None = None

    async def watch(
        self,
        sink: Callable[[NotificationInput], None],
        *,
        ready: Callable[[], None] | None = None,
    ) -> None:
        """One watch at a time: `process_name` uses the running watch's queries connection."""
        if self._watching:
            raise RuntimeError("LinuxNotificationMonitor.watch is already running")
        self._watching = True
        queue: asyncio.Queue[Message] = asyncio.Queue()
        buses: list[MessageBus] = []
        tasks: list[asyncio.Task[None]] = []
        try:
            for _ in range(2):
                try:
                    buses.append(await connect(self._bus_address, BusType.SESSION))
                except Exception:
                    raise _no_bus() from None
            monitor, queries = buses
            self._monitor, self._queries = monitor, queries
            # Handler before `BecomeMonitor`: from the first overheard message nothing is lost.
            monitor.add_message_handler(monitor_handler(monitor, queue.put_nowait))
            tasks.append(asyncio.create_task(self._serve(monitor, queries, queue, sink, ready)))
            tasks += [asyncio.create_task(self._watch_disconnect(bus)) for bus in buses]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            self._watching = False
            self._monitor = self._queries = None
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for bus in buses:
                bus.disconnect()

    async def _watch_disconnect(self, bus: MessageBus) -> None:
        await wait_disconnected(bus)
        raise _disconnected()

    async def _serve(
        self,
        monitor: MessageBus,
        queries: MessageBus,
        queue: asyncio.Queue[Message],
        sink: Callable[[NotificationInput], None],
        ready: Callable[[], None] | None,
    ) -> None:
        """Startup order from finding 2, then monitor messages one by one."""
        try:
            await become_monitor(monitor, MONITOR_RULES, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            if exc.name == "Disconnected":
                raise _disconnected() from None
            raise _denied(exc.name) from None
        try:
            names = await list_names(queries, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            if exc.name == "Disconnected":
                raise _disconnected() from None
            raise _bus_error(exc.name) from None
        for name in names:
            if name.startswith(":"):
                sink(NameAppeared(name))
        if ready is not None:
            ready()
        while True:
            msg = await queue.get()
            try:
                item = decode(msg)
            except Exception as exc:
                # Only the class name: the exception message may carry message content.
                log.warning("notification_decode_failed", error=type(exc).__name__)
                continue
            if item is not None:
                sink(item)

    async def _pid_comm(self, queries: MessageBus, name: str) -> str | None:
        pid = await connection_pid(queries, name, timeout_s=self._timeout_s)
        return None if pid is None else read_comm(pid, proc=self._proc)

    async def process_name(self, sender: str) -> str | None:
        queries = self._queries
        if queries is not None:
            return await self._process_name(queries, sender)
        # Outside `watch`: a connection of its own for this one question.
        try:
            queries = await asyncio.wait_for(
                connect(self._bus_address, BusType.SESSION), self._timeout_s
            )
        except Exception:
            raise _no_bus() from None
        try:
            return await self._process_name(queries, sender)
        finally:
            queries.disconnect()

    async def _process_name(self, queries: MessageBus, sender: str) -> str | None:
        """A vanished connection (or another failed call) has no name; a lost bus is an error."""
        try:
            return await self._pid_comm(queries, sender)
        except DBusCallError as exc:
            if exc.name == "Disconnected":
                raise _disconnected() from None
            return None

    async def app_running(self, process_name: str) -> bool:
        """Checks through a monitor like `watch` would use: a refused monitor is `DENIED`."""
        buses: list[MessageBus] = []
        try:
            for _ in range(2):
                try:
                    buses.append(
                        await asyncio.wait_for(
                            connect(self._bus_address, BusType.SESSION), self._timeout_s
                        )
                    )
                except Exception:
                    raise _no_bus() from None
            monitor, queries = buses
            # Overheard messages are discarded; the handler makes sure the monitor sends nothing.
            monitor.add_message_handler(monitor_handler(monitor, lambda _msg: None))
            try:
                await become_monitor(monitor, MONITOR_RULES, timeout_s=self._timeout_s)
            except DBusCallError as exc:
                raise _denied(exc.name) from None
            try:
                names = await list_names(queries, timeout_s=self._timeout_s)
                for name in names:
                    if name.startswith(":") and await self._pid_comm(queries, name) == process_name:
                        return True
            except DBusCallError as exc:
                raise _bus_error(exc.name) from None
            return False
        finally:
            for bus in buses:
                bus.disconnect()
