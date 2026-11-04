"""`TrayIcon` on Linux: a StatusNotifierItem with a DBusMenu on the session bus (dbus-fast).

The item (`org.kde.StatusNotifierItem` at `ITEM_PATH`) and its menu (`com.canonical.dbusmenu` at
`MENU_PATH`) are exported on a connection of their own under the name
`org.kde.StatusNotifierItem-<pid>-1`, which registers with `org.kde.StatusNotifierWatcher` (on
GNOME the AppIndicator extension) whenever the watcher has a new owner. Signatures follow the
published interfaces (KDE/freedesktop StatusNotifierItem, libdbusmenu's dbusmenu); the GNOME
extension is strict about them.
"""

import sys

assert sys.platform == "linux"

import asyncio
import contextlib
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any

import structlog
from dbus_fast import BusType, DBusError, Message, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.annotations import (
    DBusBool,
    DBusInt32,
    DBusObjectPath,
    DBusSignature,
    DBusStr,
    DBusUInt32,
    DBusVariant,
)
from dbus_fast.constants import ErrorType, NameFlag, PropertyAccess, RequestNameReply
from dbus_fast.service import ServiceInterface, dbus_method, dbus_property, dbus_signal

from zerknij.platform.linux.dbus import (
    CALL_TIMEOUT_S,
    DBUS_NAME,
    DBUS_PATH,
    DBusCallError,
    add_match,
    call,
    connect,
    name_owner,
    name_owner_rule,
    owner_change,
)
from zerknij.platform.tray import TrayCommand, TrayError, TrayState
from zerknij.platform.tray_menu import command_for, menu_items

log = structlog.get_logger(__name__)

ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"
WATCHER_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
NO_WATCHER = "brak StatusNotifierWatcher (rozszerzenie AppIndicator wyłączone?)"
NO_SESSION_BUS = "brak szyny sesji DBus"

ITEM_IFACE = "org.kde.StatusNotifierItem"
MENU_IFACE = "com.canonical.dbusmenu"
ERROR_PREFIX = "Ikona w zasobniku"
# The reason when the connection ends without an exception from dbus-fast.
DISCONNECTED = "Disconnected"
STOP_TIMEOUT_S = 1.0
NAME_TAKEN = "nazwa zajęta"
# A failed registration is tried once more after this; then the next watcher owner change.
REGISTER_RETRY_S = 1.0

ITEM_ID = "zerknij"
ICON_PREFIX = "zerknij-"
TITLE = "Zerknij"
ROOT_ID = 0
_LAYOUT_SIGNATURE = "(ia{sv}av)"
_ROOT_PROPERTIES = {"children-display": Variant("s", "submenu")}
_MAX_REVISION = 0xFFFFFFFF
# Item ids are `i` (int32); ids for status lines and separators rise up to this and wrap to 1.
_MAX_ITEM_ID = 2**31 - 1
_COMMAND_IDS = frozenset(item.id for item in menu_items(()) if item.kind == "command")


def _error(reason: str) -> TrayError:
    return TrayError(f"{ERROR_PREFIX}: {reason}")


def _invalid(text: str) -> DBusError:
    return DBusError(ErrorType.INVALID_ARGS, text)


@dataclass(frozen=True)
class _Entry:
    """One DBusMenu item: its id, its properties and, for a command, the command."""

    id: int
    properties: dict[str, Variant]
    command: TrayCommand | None = None


def _label(text: str) -> Variant:
    # DBusMenu reads "_" as a mnemonic marker; "__" is a literal underscore.
    return Variant("s", text.replace("_", "__"))


class _Ids:
    """Ids for status lines and separators: rising across layouts, never 0 (the root) or a
    command id.

    A DBusMenu client re-reads only `type` and `children-display` of an id it already knows after
    `LayoutUpdated` (the GNOME AppIndicator extension), so an id never comes back with different
    content; it wraps to 1 only after `_MAX_ITEM_ID`.
    """

    def __init__(self) -> None:
        self._last = 0

    def next(self) -> int:
        while True:
            self._last = self._last % _MAX_ITEM_ID + 1
            if self._last not in _COMMAND_IDS:
                return self._last


def _entries(lines: tuple[str, ...], ids: _Ids) -> tuple[_Entry, ...]:
    """The menu's items: commands keep their menu ids, status lines and separators get fresh ids
    from `ids`."""
    entries: list[_Entry] = []
    for item in menu_items(lines):
        if item.kind == "command":
            entries.append(_Entry(item.id, {"label": _label(item.label)}, command_for(item.id)))
        elif item.kind == "status":
            entries.append(
                _Entry(ids.next(), {"label": _label(item.label), "enabled": Variant("b", False)})
            )
        else:
            entries.append(_Entry(ids.next(), {"type": Variant("s", "separator")}))
    return tuple(entries)


def _pick(properties: dict[str, Variant], names: Sequence[str]) -> dict[str, Variant]:
    """The properties asked for; all of them for an empty list."""
    if not names:
        return dict(properties)
    return {name: value for name, value in properties.items() if name in names}


class _Model:
    """What the icon shows: the latest state, the menu built from its lines and its revision."""

    def __init__(self) -> None:
        self.state: TrayState | None = None
        self.revision = 1
        self.root = _Entry(ROOT_ID, _ROOT_PROPERTIES)
        self._ids = _Ids()
        self.entries = _entries((), self._ids)
        self.by_id = self._index()

    def _index(self) -> dict[int, _Entry]:
        return {entry.id: entry for entry in (self.root, *self.entries)}

    @property
    def lines(self) -> tuple[str, ...]:
        return self.state.lines if self.state is not None else ()

    @property
    def icon_name(self) -> str:
        # A name of our own: the GNOME AppIndicator extension looks `IconName` up in the icon
        # themes before `IconThemePath`, and a theme has e.g. `error` (Humanity).
        return ICON_PREFIX + self.state.icon.stem if self.state is not None else ""

    @property
    def icon_theme_path(self) -> str:
        return str(self.state.icon.parent) if self.state is not None else ""

    @property
    def tooltip(self) -> str:
        return self.state.tooltip if self.state is not None else ""

    def set_lines(self, lines: tuple[str, ...]) -> None:
        self.entries = _entries(lines, self._ids)
        self.by_id = self._index()
        self.revision = self.revision % _MAX_REVISION + 1

    def node(self, entry: _Entry, names: Sequence[str], children: bool) -> list[Any]:
        nested = (
            [Variant(_LAYOUT_SIGNATURE, self.node(child, names, False)) for child in self.entries]
            if children and entry is self.root
            else []
        )
        return [entry.id, _pick(entry.properties, names), nested]

    def entry(self, item_id: int) -> _Entry:
        found = self.by_id.get(item_id)
        if found is None:
            raise _invalid(f"Unknown menu item {item_id}")
        return found


def _answer[T](member: str, build: Callable[[], T]) -> T:
    """`build()`; an unexpected exception is logged and becomes a DBus error reply (dbus-fast
    sends it), never anything else."""
    try:
        return build()
    except DBusError:
        raise
    except Exception as exc:
        log.warning("tray_call_failed", member=member, error=type(exc).__name__)
        raise DBusError(ErrorType.FAILED, f"{member}: {type(exc).__name__}") from None


class _Item(ServiceInterface):
    """`org.kde.StatusNotifierItem`: read-only properties; the methods do nothing (the menu opens
    on a click because `ItemIsMenu` is true)."""

    def __init__(self, model: _Model) -> None:
        super().__init__(ITEM_IFACE)
        self._model = model

    @dbus_property(access=PropertyAccess.READ)
    def Category(self) -> DBusStr:
        return "ApplicationStatus"

    @dbus_property(access=PropertyAccess.READ)
    def Id(self) -> DBusStr:
        return ITEM_ID

    @dbus_property(access=PropertyAccess.READ)
    def Title(self) -> DBusStr:
        return TITLE

    @dbus_property(access=PropertyAccess.READ)
    def Status(self) -> DBusStr:
        return "Active"

    @dbus_property(access=PropertyAccess.READ)
    def IconName(self) -> DBusStr:
        return self._model.icon_name

    @dbus_property(access=PropertyAccess.READ)
    def IconThemePath(self) -> DBusStr:
        return self._model.icon_theme_path

    @dbus_property(access=PropertyAccess.READ)
    def ToolTip(self) -> Annotated[list[Any], DBusSignature("(sa(iiay)ss)")]:
        return ["", [], TITLE, self._model.tooltip]

    @dbus_property(access=PropertyAccess.READ)
    def ItemIsMenu(self) -> DBusBool:
        return True

    @dbus_property(access=PropertyAccess.READ)
    def Menu(self) -> DBusObjectPath:
        return MENU_PATH

    @dbus_method()
    def Activate(self, x: DBusInt32, y: DBusInt32) -> None:
        return None

    @dbus_method()
    def SecondaryActivate(self, x: DBusInt32, y: DBusInt32) -> None:
        return None

    @dbus_method()
    def ContextMenu(self, x: DBusInt32, y: DBusInt32) -> None:
        return None

    @dbus_method()
    def Scroll(self, delta: DBusInt32, orientation: DBusStr) -> None:
        return None

    @dbus_signal()
    def NewIcon(self) -> None:
        return None

    @dbus_signal()
    def NewToolTip(self) -> None:
        return None

    @dbus_signal()
    def NewTitle(self) -> None:
        return None

    @dbus_signal()
    def NewStatus(self, status: str) -> DBusStr:
        return status


class _Menu(ServiceInterface):
    """`com.canonical.dbusmenu`: a flat menu under the root; a "clicked" event on a command item
    hands its command to `on_click`."""

    def __init__(self, model: _Model, on_click: Callable[[TrayCommand], object]) -> None:
        super().__init__(MENU_IFACE)
        self._model = model
        self._on_click = on_click

    @dbus_property(access=PropertyAccess.READ)
    def Version(self) -> DBusUInt32:
        return 3

    @dbus_property(access=PropertyAccess.READ)
    def TextDirection(self) -> DBusStr:
        return "ltr"

    @dbus_property(access=PropertyAccess.READ)
    def Status(self) -> DBusStr:
        return "normal"

    @dbus_property(access=PropertyAccess.READ)
    def IconThemePath(self) -> Annotated[list[str], DBusSignature("as")]:
        return []

    @dbus_method()
    def GetLayout(
        self,
        parent_id: DBusInt32,
        recursion_depth: DBusInt32,
        property_names: Annotated[list[str], DBusSignature("as")],
    ) -> Annotated[list[Any], DBusSignature("u(ia{sv}av)")]:
        def build() -> list[Any]:
            model = self._model
            entry = model.entry(parent_id)
            return [model.revision, model.node(entry, property_names, recursion_depth != 0)]

        return _answer("GetLayout", build)

    @dbus_method()
    def GetGroupProperties(
        self,
        ids: Annotated[list[int], DBusSignature("ai")],
        property_names: Annotated[list[str], DBusSignature("as")],
    ) -> Annotated[list[Any], DBusSignature("a(ia{sv})")]:
        def build() -> list[Any]:
            model = self._model
            wanted = ids or list(model.by_id)
            return [
                [item_id, _pick(model.by_id[item_id].properties, property_names)]
                for item_id in wanted
                if item_id in model.by_id
            ]

        return _answer("GetGroupProperties", build)

    @dbus_method()
    def GetProperty(self, item_id: DBusInt32, name: DBusStr) -> DBusVariant:
        def build() -> Variant:
            value = self._model.entry(item_id).properties.get(name)
            if value is None:
                raise _invalid(f"Menu item {item_id} has no property {name}")
            return value

        return _answer("GetProperty", build)

    @dbus_method()
    def Event(
        self, item_id: DBusInt32, event_id: DBusStr, data: DBusVariant, timestamp: DBusUInt32
    ) -> None:
        _answer("Event", lambda: self._handle(item_id, event_id))

    @dbus_method()
    def EventGroup(
        self, events: Annotated[list[Any], DBusSignature("a(isvu)")]
    ) -> Annotated[list[int], DBusSignature("ai")]:
        def build() -> list[int]:
            unknown = []
            for item_id, event_id, _data, _timestamp in events:
                if item_id in self._model.by_id:
                    self._handle(item_id, event_id)
                else:
                    unknown.append(item_id)
            return unknown

        return _answer("EventGroup", build)

    @dbus_method()
    def AboutToShow(self, item_id: DBusInt32) -> DBusBool:
        return False

    @dbus_method()
    def AboutToShowGroup(
        self, ids: Annotated[list[int], DBusSignature("ai")]
    ) -> Annotated[list[list[int]], DBusSignature("aiai")]:
        return [[], [item_id for item_id in ids if item_id not in self._model.by_id]]

    @dbus_signal()
    def LayoutUpdated(
        self, revision: int, parent: int
    ) -> Annotated[list[int], DBusSignature("ui")]:
        return [revision, parent]

    @dbus_signal()
    def ItemsPropertiesUpdated(self) -> Annotated[list[Any], DBusSignature("a(ia{sv})a(ias)")]:
        return [[], []]

    def _handle(self, item_id: int, event_id: str) -> None:
        if event_id != "clicked":
            return
        entry = self._model.by_id.get(item_id)
        if entry is not None and entry.command is not None:
            self._on_click(entry.command)


@dataclass
class _Live:
    """One `run`: its connection, the exported objects and its registration tasks."""

    bus: MessageBus
    item: _Item
    menu: _Menu
    tasks: set[asyncio.Task[None]] = field(default_factory=set)
    registered: str | None = None
    no_watcher_logged: bool = False


class LinuxTray:
    """`TrayIcon` as a StatusNotifierItem; `bus_address` and `pid` are test seams (`None`: the
    session bus from the environment, this process)."""

    def __init__(self, *, bus_address: str | None = None, pid: int | None = None) -> None:
        self._bus_address = bus_address
        self._name = f"org.kde.StatusNotifierItem-{os.getpid() if pid is None else pid}-1"
        self._model = _Model()
        self._live: _Live | None = None

    def show(self, state: TrayState) -> None:
        model = self._model
        icon = (model.icon_name, model.icon_theme_path)
        tooltip = model.tooltip
        lines = model.lines
        model.state = state
        if state.lines != lines:
            model.set_lines(state.lines)
        live = self._live
        if live is None or not live.bus.connected:
            return
        try:
            if (model.icon_name, model.icon_theme_path) != icon:
                live.item.NewIcon()
            if model.tooltip != tooltip:
                live.item.NewToolTip()
            if state.lines != lines:
                live.menu.LayoutUpdated(model.revision, ROOT_ID)
        except Exception as exc:
            log.warning("tray_signal_failed", error=type(exc).__name__)

    async def run(self, on_command: Callable[[TrayCommand], None]) -> None:
        try:
            bus = await asyncio.wait_for(
                connect(self._bus_address, BusType.SESSION), CALL_TIMEOUT_S
            )
        except Exception as exc:
            raise _error(type(exc).__name__) from exc
        loop = asyncio.get_running_loop()
        # Commands reach `on_command` on the loop after the reply, never inside the handler.
        live = _Live(
            bus,
            _Item(self._model),
            _Menu(
                self._model,
                lambda command: loop.call_soon(self._deliver, live, on_command, command),
            ),
        )
        try:
            try:
                await self._start(live)
            except TrayError:
                raise
            except Exception as exc:
                raise _error(type(exc).__name__) from exc
            reason = DISCONNECTED
            try:
                await bus.wait_for_disconnect()  # type: ignore[no-untyped-call]
            except Exception as exc:
                reason = type(exc).__name__
            raise _error(reason)
        finally:
            if self._live is live:
                self._live = None
            for task in live.tasks:
                task.cancel()
            await self._close(live)

    async def host_problem(self) -> str | None:
        try:
            bus = await asyncio.wait_for(
                connect(self._bus_address, BusType.SESSION), CALL_TIMEOUT_S
            )
        except Exception:
            return NO_SESSION_BUS
        try:
            body = await call(
                bus,
                destination=DBUS_NAME,
                path=DBUS_PATH,
                interface=DBUS_NAME,
                member="NameHasOwner",
                signature="s",
                body=[WATCHER_NAME],
            )
        except DBusCallError:
            return NO_SESSION_BUS
        finally:
            bus.disconnect()
        return None if body and body[0] is True else NO_WATCHER

    async def _start(self, live: _Live) -> None:
        bus = live.bus
        bus.export(ITEM_PATH, live.item)
        bus.export(MENU_PATH, live.menu)
        # From here `show` emits its signals on this connection.
        self._live = live
        bus.add_message_handler(lambda message: self._on_message(live, message))
        await add_match(bus, name_owner_rule(WATCHER_NAME))
        reply = await asyncio.wait_for(
            bus.request_name(self._name, NameFlag.DO_NOT_QUEUE), CALL_TIMEOUT_S
        )
        if reply not in (RequestNameReply.PRIMARY_OWNER, RequestNameReply.ALREADY_OWNER):
            raise _error(NAME_TAKEN)
        self._watcher_owner(live, await name_owner(bus, WATCHER_NAME))

    def _on_message(self, live: _Live, message: Message) -> None:
        """Follows the watcher's owner; never raises into dbus-fast and never claims a message."""
        try:
            changed, owner = owner_change(message, WATCHER_NAME)
            if changed:
                self._watcher_owner(live, owner)
        except Exception as exc:
            log.warning("tray_message_failed", error=type(exc).__name__)

    def _watcher_owner(self, live: _Live, owner: str | None) -> None:
        if owner is None:
            live.registered = None
            if not live.no_watcher_logged:
                live.no_watcher_logged = True
                log.info("tray_no_watcher")
            return
        if owner == live.registered:
            return
        live.registered = owner
        task = asyncio.get_running_loop().create_task(self._register(live, owner))
        live.tasks.add(task)
        task.add_done_callback(live.tasks.discard)

    async def _register(self, live: _Live, owner: str) -> None:
        """Registers with the watcher `owner`, trying once more after `REGISTER_RETRY_S`."""
        for attempt in range(2):
            if attempt:
                await asyncio.sleep(REGISTER_RETRY_S)
                if live.registered != owner:
                    return  # the watcher changed meanwhile: its own registration runs
            try:
                await call(
                    live.bus,
                    destination=owner,
                    path=WATCHER_PATH,
                    interface=WATCHER_NAME,
                    member="RegisterStatusNotifierItem",
                    signature="s",
                    body=[self._name],
                )
            except DBusCallError as exc:
                log.warning("tray_register_failed", error=exc.name, attempt=attempt + 1)
            else:
                log.info("tray_registered")
                return
        # A watcher that comes back registers through `NameOwnerChanged`; a lost connection ends
        # `run`.
        if live.registered == owner:
            live.registered = None

    def _deliver(
        self, live: _Live, on_command: Callable[[TrayCommand], None], command: TrayCommand
    ) -> None:
        if self._live is not live:
            return
        try:
            on_command(command)
        except Exception as exc:
            log.warning("tray_command_failed", command=str(command), error=type(exc).__name__)

    async def _close(self, live: _Live) -> None:
        """Releases the name and disconnects, so the icon goes; bounded by `STOP_TIMEOUT_S`."""
        bus = live.bus
        try:
            if bus.connected:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(bus.release_name(self._name), STOP_TIMEOUT_S)
        finally:
            # Also when a second cancel interrupts the release: the connection never stays.
            bus.disconnect()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(bus.wait_for_disconnect(), STOP_TIMEOUT_S)  # type: ignore[no-untyped-call]
