"""`LinuxTray`: a StatusNotifierItem with a DBusMenu on a private bus, with a fake watcher."""

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from dbus_fast import DBusError, Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.annotations import DBusStr
from dbus_fast.introspection import Node
from dbus_fast.service import ServiceInterface, dbus_method
from structlog.testing import capture_logs

from tests.helpers.fake_dbus import start_private_bus
from tests.helpers.wait import wait_until
from zerknij.platform import Capability
from zerknij.platform import linux as linux_platform_module
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux import tray as tray_module
from zerknij.platform.linux.dbus import (
    DBusCallError,
    add_match,
    call,
    get_property,
    list_names,
    name_owner,
)
from zerknij.platform.linux.tray import (
    ITEM_PATH,
    MENU_PATH,
    NO_WATCHER,
    WATCHER_NAME,
    WATCHER_PATH,
    LinuxTray,
)
from zerknij.platform.tray import TrayCommand, TrayError, TrayIcon, TrayState
from zerknij.platform.tray_menu import MENU_OPEN_DISPLAY, MENU_OPEN_SETTINGS, MENU_QUIT

pytestmark = pytest.mark.linux_only

PID = 4242
ITEM_NAME = f"org.kde.StatusNotifierItem-{PID}-1"
ITEM_IFACE = "org.kde.StatusNotifierItem"
MENU_IFACE = "com.canonical.dbusmenu"
ICONS = Path("/opt/zerknij/icons")
OK = TrayState(icon=ICONS / "ok.ico", tooltip="Zerknij: działa", lines=())
FAILING = TrayState(
    icon=ICONS / "error.ico",
    tooltip="Zerknij: 1 błąd",
    lines=("Ekran: podłączony (ttyACM0)", "Pogoda: błąd"),
)
NOWHERE = "unix:path=/nonexistent/zerknij-test-tray-bus"


class FakeWatcher(ServiceInterface):
    """Records registrations; the first `failures` calls get an error reply."""

    def __init__(self, failures: int = 0) -> None:
        super().__init__(WATCHER_NAME)
        self.registered: list[str] = []
        self.calls = 0
        self._failures = failures

    @dbus_method()
    def RegisterStatusNotifierItem(self, service: DBusStr) -> None:
        self.calls += 1
        if self.calls <= self._failures:
            raise DBusError("org.kde.StatusNotifierWatcher.Error.Busy", "not now")
        self.registered.append(service)


@contextlib.asynccontextmanager
async def watcher(address: str, failures: int = 0) -> AsyncIterator[FakeWatcher]:
    """The watcher on a connection of its own; leaving the context drops it from the bus."""
    bus = await MessageBus(bus_address=address).connect()
    service = FakeWatcher(failures)
    bus.export(WATCHER_PATH, service)
    await bus.request_name(WATCHER_NAME)
    try:
        yield service
    finally:
        bus.disconnect()
        with contextlib.suppress(Exception, TimeoutError):
            await asyncio.wait_for(bus.wait_for_disconnect(), 1.0)  # type: ignore[no-untyped-call]


@dataclass
class Client:
    bus: MessageBus
    signals: list[Message] = field(default_factory=list)
    commands: list[TrayCommand] = field(default_factory=list)

    async def call(
        self, path: str, interface: str, member: str, signature: str = "", *body: Any
    ) -> list[Any]:
        return await call(
            self.bus,
            destination=ITEM_NAME,
            path=path,
            interface=interface,
            member=member,
            signature=signature,
            body=list(body),
        )

    async def item(self, name: str) -> Any:
        return await get_property(self.bus, ITEM_NAME, ITEM_PATH, ITEM_IFACE, name)

    async def menu(self, name: str) -> Any:
        return await get_property(self.bus, ITEM_NAME, MENU_PATH, MENU_IFACE, name)

    async def layout(self) -> tuple[int, list[Any]]:
        revision, root = await self.call(MENU_PATH, MENU_IFACE, "GetLayout", "iias", 0, -1, [])
        return revision, root

    def names(self) -> list[str]:
        return [str(signal.member) for signal in self.signals]

    async def owner(self) -> str | None:
        return await name_owner(self.bus, ITEM_NAME)


@contextlib.asynccontextmanager
async def client(address: str) -> AsyncIterator[Client]:
    bus = await MessageBus(bus_address=address).connect()
    result = Client(bus)

    def collect(message: Message) -> None:
        if message.message_type == MessageType.SIGNAL and message.interface in (
            ITEM_IFACE,
            MENU_IFACE,
        ):
            result.signals.append(message)

    bus.add_message_handler(collect)
    await add_match(bus, f"type='signal',path='{ITEM_PATH}'")
    await add_match(bus, f"type='signal',path='{MENU_PATH}'")
    try:
        yield result
    finally:
        bus.disconnect()


async def wait_for_owner(peer: Client) -> None:
    deadline = time.monotonic() + 2.0
    while await peer.owner() is None:
        assert time.monotonic() < deadline, "the item never took its name"
        await asyncio.sleep(0.01)


@contextlib.asynccontextmanager
async def running(
    tray: LinuxTray, address: str, on_command: Callable[[TrayCommand], None] | None = None
) -> AsyncIterator[Client]:
    async with client(address) as peer:
        task = asyncio.create_task(tray.run(on_command or peer.commands.append))
        try:
            await wait_for_owner(peer)
            yield peer
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def make_tray(address: str) -> LinuxTray:
    return LinuxTray(bus_address=address, pid=PID)


def children(root: list[Any]) -> list[tuple[int, dict[str, Any]]]:
    """(id, properties without variants) of each child of the root."""
    assert root[0] == 0
    result = []
    for child in root[2]:
        assert isinstance(child, Variant)
        assert child.signature == "(ia{sv}av)"
        item_id, props, grandchildren = child.value
        assert grandchildren == []
        result.append((item_id, {name: value.value for name, value in props.items()}))
    return result


def labels(root: list[Any]) -> list[str]:
    return [props.get("label", "-") for _, props in children(root)]


def test_is_a_tray_icon() -> None:
    tray: TrayIcon = LinuxTray()
    assert tray is not None


def test_constants() -> None:
    assert ITEM_PATH == "/StatusNotifierItem"
    assert MENU_PATH == "/MenuBar"
    assert WATCHER_NAME == "org.kde.StatusNotifierWatcher"
    assert WATCHER_PATH == "/StatusNotifierWatcher"
    assert NO_WATCHER == "brak StatusNotifierWatcher (rozszerzenie AppIndicator wyłączone?)"


async def test_registers_with_watcher(private_bus: str) -> None:
    async with watcher(private_bus) as fake, running(make_tray(private_bus), private_bus):
        await wait_until(lambda: fake.registered == [ITEM_NAME])


async def test_item_properties(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(OK)
    async with running(tray, private_bus) as peer:
        assert await peer.item("Category") == "ApplicationStatus"
        assert await peer.item("Id") == "zerknij"
        assert await peer.item("Title") == "Zerknij"
        assert await peer.item("Status") == "Active"
        assert await peer.item("IconName") == "zerknij-ok"
        assert await peer.item("IconThemePath") == str(ICONS)
        assert await peer.item("ItemIsMenu") is True
        assert await peer.item("Menu") == MENU_PATH
        [everything] = await peer.call(
            ITEM_PATH, "org.freedesktop.DBus.Properties", "GetAll", "s", ITEM_IFACE
        )
        assert everything["Menu"].signature == "o"
        assert everything["ItemIsMenu"].signature == "b"
        assert everything["IconThemePath"].signature == "s"
        for method, signature, body in (
            ("Activate", "ii", (1, 2)),
            ("SecondaryActivate", "ii", (1, 2)),
            ("ContextMenu", "ii", (1, 2)),
            ("Scroll", "is", (1, "vertical")),
        ):
            assert await peer.call(ITEM_PATH, ITEM_IFACE, method, signature, *body) == []
        assert await peer.menu("Version") == 3
        assert await peer.menu("TextDirection") == "ltr"
        assert await peer.menu("Status") == "normal"
        assert await peer.menu("IconThemePath") == []
    assert peer.commands == []


async def test_tooltip_property(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(FAILING)
    async with running(tray, private_bus) as peer:
        [value] = await peer.call(
            ITEM_PATH, "org.freedesktop.DBus.Properties", "Get", "ss", ITEM_IFACE, "ToolTip"
        )
        assert value.signature == "(sa(iiay)ss)"
        assert value.value == ("", [], "Zerknij", "Zerknij: 1 błąd")


async def test_menu_layout_without_lines(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(OK)
    async with running(tray, private_bus) as peer:
        revision, root = await peer.layout()
        assert revision >= 1
        assert root[1]["children-display"] == Variant("s", "submenu")
        items = children(root)
        assert [item_id for item_id, _ in items][0:2] == [MENU_OPEN_DISPLAY, MENU_OPEN_SETTINGS]
        assert items[-1] == (MENU_QUIT, {"label": "Zakończ"})
        assert items[0] == (MENU_OPEN_DISPLAY, {"label": "Otwórz ekran"})
        assert items[1] == (MENU_OPEN_SETTINGS, {"label": "Otwórz ustawienia"})
        assert items[2][1] == {"type": "separator"}
        assert len(items) == 4
        # Only the item asked for, without children.
        _, single = await peer.call(
            MENU_PATH, MENU_IFACE, "GetLayout", "iias", MENU_QUIT, -1, ["label"]
        )
        assert single == (MENU_QUIT, {"label": Variant("s", "Zakończ")}, [])
        _, bare = await peer.call(MENU_PATH, MENU_IFACE, "GetLayout", "iias", 0, 0, [])
        assert bare[2] == []


async def test_menu_layout_with_status_lines_disabled(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(FAILING)
    async with running(tray, private_bus) as peer:
        _, root = await peer.layout()
        items = children(root)
        assert labels(root) == [
            "Ekran: podłączony (ttyACM0)",
            "Pogoda: błąd",
            "-",
            "Otwórz ekran",
            "Otwórz ustawienia",
            "-",
            "Zakończ",
        ]
        assert items[0][1] == {"label": "Ekran: podłączony (ttyACM0)", "enabled": False}
        assert items[1][1] == {"label": "Pogoda: błąd", "enabled": False}
        assert items[2][1] == {"type": "separator"}
        ids = [item_id for item_id, _ in items]
        assert len(set(ids)) == len(ids)
        assert 0 not in ids
        assert ids[3:] == [MENU_OPEN_DISPLAY, MENU_OPEN_SETTINGS, ids[5], MENU_QUIT]
        [group] = await peer.call(
            MENU_PATH, MENU_IFACE, "GetGroupProperties", "aias", [ids[1], MENU_QUIT], []
        )
        assert [(item_id, {k: v.value for k, v in props.items()}) for item_id, props in group] == [
            (ids[1], {"label": "Pogoda: błąd", "enabled": False}),
            (MENU_QUIT, {"label": "Zakończ"}),
        ]
        [every] = await peer.call(MENU_PATH, MENU_IFACE, "GetGroupProperties", "aias", [], [])
        assert [item_id for item_id, _ in every] == [0, *ids]
        [enabled] = await peer.call(MENU_PATH, MENU_IFACE, "GetProperty", "is", ids[0], "enabled")
        assert enabled == Variant("b", False)


async def test_click_event_calls_command(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(OK)
    async with running(tray, private_bus) as peer:
        clicked = Variant("s", "")
        await peer.call(MENU_PATH, MENU_IFACE, "Event", "isvu", MENU_QUIT, "clicked", clicked, 0)
        await wait_until(lambda: peer.commands == [TrayCommand.QUIT])
        [errors] = await peer.call(
            MENU_PATH,
            MENU_IFACE,
            "EventGroup",
            "a(isvu)",
            [
                [MENU_OPEN_SETTINGS, "clicked", clicked, 0],
                [MENU_OPEN_DISPLAY, "hovered", clicked, 0],
                [999, "clicked", clicked, 0],
            ],
        )
        assert errors == [999]
        await wait_until(lambda: len(peer.commands) == 2)
        await asyncio.sleep(0.05)
        assert peer.commands == [TrayCommand.QUIT, TrayCommand.OPEN_SETTINGS]
        assert await peer.call(MENU_PATH, MENU_IFACE, "AboutToShow", "i", 0) == [False]
        assert await peer.call(
            MENU_PATH, MENU_IFACE, "AboutToShowGroup", "ai", [0, MENU_QUIT, 999]
        ) == [[], [999]]


async def test_click_on_status_line_does_nothing(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(FAILING)
    async with running(tray, private_bus) as peer:
        _, root = await peer.layout()
        clicked = Variant("s", "")
        for item_id, _ in children(root)[:3]:
            await peer.call(MENU_PATH, MENU_IFACE, "Event", "isvu", item_id, "clicked", clicked, 0)
        # The root: the shell sends "opened" and "closed" for it.
        await peer.call(MENU_PATH, MENU_IFACE, "Event", "isvu", 0, "opened", clicked, 0)
        await peer.call(MENU_PATH, MENU_IFACE, "Event", "isvu", 0, "clicked", clicked, 0)
        await asyncio.sleep(0.05)
        assert peer.commands == []


async def test_command_error_logged(private_bus: str) -> None:
    def failing(command: TrayCommand) -> None:
        raise RuntimeError("tajne")

    tray = make_tray(private_bus)
    tray.show(OK)
    with capture_logs() as logs:
        async with running(tray, private_bus, failing) as peer:
            clicked = Variant("s", "")
            await peer.call(
                MENU_PATH, MENU_IFACE, "Event", "isvu", MENU_QUIT, "clicked", clicked, 0
            )
            await wait_until(lambda: any(e["event"] == "tray_command_failed" for e in logs))
            # The menu stays.
            _, root = await peer.layout()
            assert labels(root)[-1] == "Zakończ"
    [entry] = [e for e in logs if e["event"] == "tray_command_failed"]
    assert entry["command"] == "quit"
    assert entry["error"] == "RuntimeError"
    assert "tajne" not in repr(logs)


async def test_show_emits_new_icon_and_tooltip(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(OK)
    async with running(tray, private_bus) as peer:
        tray.show(OK)  # unchanged: no signal
        tray.show(OK.__class__(icon=FAILING.icon, tooltip=OK.tooltip, lines=()))
        await wait_until(lambda: peer.names() == ["NewIcon"])
        assert await peer.item("IconName") == "zerknij-error"
        tray.show(OK.__class__(icon=FAILING.icon, tooltip="Zerknij: inny", lines=()))
        await wait_until(lambda: peer.names() == ["NewIcon", "NewToolTip"])
        [tooltip] = await peer.call(
            ITEM_PATH, "org.freedesktop.DBus.Properties", "Get", "ss", ITEM_IFACE, "ToolTip"
        )
        assert tooltip.value[3] == "Zerknij: inny"
        await asyncio.sleep(0.05)
        assert peer.names() == ["NewIcon", "NewToolTip"]
        assert {signal.interface for signal in peer.signals} == {ITEM_IFACE}


async def test_show_lines_emits_layout_updated_with_new_revision(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(OK)
    async with running(tray, private_bus) as peer:
        before, _ = await peer.layout()
        tray.show(TrayState(icon=OK.icon, tooltip=OK.tooltip, lines=("Pogoda: błąd",)))
        await wait_until(lambda: peer.names() == ["LayoutUpdated"])
        [signal] = peer.signals
        assert signal.interface == MENU_IFACE
        assert signal.signature == "ui"
        assert signal.body == [before + 1, 0]
        after, root = await peer.layout()
        assert after == before + 1
        assert labels(root)[0] == "Pogoda: błąd"


async def test_show_before_run(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(OK)
    tray.show(FAILING)
    async with running(tray, private_bus) as peer:
        assert await peer.item("IconName") == "zerknij-error"
        _, root = await peer.layout()
        assert labels(root)[1] == "Pogoda: błąd"
        await asyncio.sleep(0.05)
        assert peer.signals == []


async def test_no_watcher_then_watcher_appears_registers(private_bus: str) -> None:
    with capture_logs() as logs:
        async with running(make_tray(private_bus), private_bus):
            await wait_until(lambda: any(e["event"] == "tray_no_watcher" for e in logs))
            async with watcher(private_bus) as fake:
                await wait_until(lambda: fake.registered == [ITEM_NAME])
    assert [e["event"] for e in logs].count("tray_no_watcher") == 1


async def test_watcher_restart_registers_again(private_bus: str) -> None:
    async with running(make_tray(private_bus), private_bus):
        async with watcher(private_bus) as first:
            await wait_until(lambda: first.registered == [ITEM_NAME])
        async with watcher(private_bus) as second:
            await wait_until(lambda: second.registered == [ITEM_NAME])
        await asyncio.sleep(0.05)
        assert first.registered == [ITEM_NAME]
        assert second.registered == [ITEM_NAME]


async def test_cancel_releases_name(private_bus: str) -> None:
    async with client(private_bus) as peer:
        before = set(await list_names(peer.bus))
        task = asyncio.create_task(make_tray(private_bus).run(peer.commands.append))
        await wait_for_owner(peer)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await peer.owner() is None
        await wait_until_names(peer, before)


async def wait_until_names(peer: Client, expected: set[str]) -> None:
    deadline = time.monotonic() + 2.0
    while set(await list_names(peer.bus)) != expected:
        assert time.monotonic() < deadline, "a connection outlived the tray"
        await asyncio.sleep(0.01)


async def test_register_failure_retried_once(
    monkeypatch: pytest.MonkeyPatch, private_bus: str
) -> None:
    monkeypatch.setattr(tray_module, "REGISTER_RETRY_S", 0.05)
    with capture_logs() as logs:
        async with watcher(private_bus, failures=1) as fake:
            async with running(make_tray(private_bus), private_bus):
                await wait_until(lambda: fake.registered == [ITEM_NAME])
    assert fake.calls == 2
    assert [e["attempt"] for e in logs if e["event"] == "tray_register_failed"] == [1]


async def test_register_gives_up_after_the_retry_until_the_watcher_changes(
    monkeypatch: pytest.MonkeyPatch, private_bus: str
) -> None:
    monkeypatch.setattr(tray_module, "REGISTER_RETRY_S", 0.05)
    async with running(make_tray(private_bus), private_bus):
        async with watcher(private_bus, failures=5) as failing:
            await wait_until(lambda: failing.calls == 2)
            await asyncio.sleep(0.2)
            assert failing.calls == 2
        async with watcher(private_bus) as fresh:
            await wait_until(lambda: fresh.registered == [ITEM_NAME])


async def test_name_taken_raises_tray_error(private_bus: str) -> None:
    holder = await MessageBus(bus_address=private_bus).connect()
    try:
        await holder.request_name(ITEM_NAME)
        tray = make_tray(private_bus)
        with pytest.raises(TrayError) as excinfo:
            await tray.run(lambda command: None)
        assert excinfo.value.message == "Ikona w zasobniku: nazwa zajęta"
        tray.show(FAILING)  # after the failed run: no effect, no exception
    finally:
        holder.disconnect()


async def test_second_cancel_while_closing_still_disconnects(private_bus: str) -> None:
    async with client(private_bus) as peer:
        before = set(await list_names(peer.bus))
        task = asyncio.create_task(make_tray(private_bus).run(peer.commands.append))
        await wait_for_owner(peer)
        task.cancel()
        await asyncio.sleep(0)  # `run` is now releasing the name
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await wait_until_names(peer, before)


async def test_ids_never_reused_for_other_content(private_bus: str) -> None:
    tray = make_tray(private_bus)
    states = [
        OK,
        FAILING,
        TrayState(icon=OK.icon, tooltip=OK.tooltip, lines=("Pogoda: błąd",)),
        OK,
        FAILING,
    ]
    async with running(tray, private_bus) as peer:
        seen: dict[int, dict[str, Any]] = {}
        for state in states:
            tray.show(state)
            _, root = await peer.layout()
            for item_id, props in children(root):
                assert seen.setdefault(item_id, props) == props, item_id
        assert len(seen) > len(children(root))


async def test_cancel_with_pending_layout_call_is_prompt(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(FAILING)
    async with client(private_bus) as peer:
        task = asyncio.create_task(tray.run(peer.commands.append))
        await wait_for_owner(peer)
        pending = asyncio.create_task(peer.layout())
        await asyncio.sleep(0)
        started = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert time.monotonic() - started < 0.5
        with contextlib.suppress(DBusCallError):
            await pending


async def test_show_after_cancel_does_nothing(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(OK)
    async with running(tray, private_bus) as peer:
        pass
    tray.show(FAILING)
    tray.show(OK)
    await asyncio.sleep(0.05)
    assert peer.signals == []


async def test_many_shows_keep_one_connection(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(OK)
    async with running(tray, private_bus) as peer:
        names = set(await list_names(peer.bus))
        tasks = len(asyncio.all_tasks())
        first, _ = await peer.layout()
        for index in range(100):
            tray.show(FAILING if index % 2 == 0 else OK)
        await wait_until(lambda: peer.names().count("LayoutUpdated") == 100)
        assert peer.names().count("NewIcon") == 100
        assert set(await list_names(peer.bus)) == names
        assert len(asyncio.all_tasks()) == tasks
        revision, root = await peer.layout()
        assert revision == first + 100
        assert labels(root)[0] == "Otwórz ekran"


async def test_bus_unreachable_raises_tray_error() -> None:
    with pytest.raises(TrayError) as excinfo:
        await LinuxTray(bus_address=NOWHERE, pid=PID).run(lambda command: None)
    assert excinfo.value.message.startswith("Ikona w zasobniku: ")
    assert "nonexistent" not in excinfo.value.message


async def test_connection_lost_raises_tray_error() -> None:
    async with start_private_bus() as bus:
        tray = make_tray(bus.address)
        async with client(bus.address) as peer:
            task = asyncio.create_task(tray.run(peer.commands.append))
            await wait_for_owner(peer)
            bus.kill()
            with pytest.raises(TrayError) as excinfo:
                await asyncio.wait_for(task, 2.0)
    assert excinfo.value.message.startswith("Ikona w zasobniku: ")
    tray.show(OK)  # after the loss: no effect, no exception


async def test_failing_calls_reply_with_errors_and_keep_the_connection(
    private_bus: str,
) -> None:
    tray = make_tray(private_bus)
    tray.show(OK)
    async with running(tray, private_bus) as peer:
        for member, signature, body in (
            ("GetLayout", "iias", (999, -1, [])),
            ("GetProperty", "is", (999, "label")),
            ("GetProperty", "is", (MENU_QUIT, "icon-name")),
        ):
            with pytest.raises(DBusCallError) as excinfo:
                await peer.call(MENU_PATH, MENU_IFACE, member, signature, *body)
            assert excinfo.value.name == "org.freedesktop.DBus.Error.InvalidArgs"
        _, root = await peer.layout()
        assert labels(root)[-1] == "Zakończ"


async def test_host_problem_with_and_without_watcher(private_bus: str) -> None:
    tray = make_tray(private_bus)
    assert await tray.host_problem() == NO_WATCHER
    async with watcher(private_bus):
        assert await tray.host_problem() is None
    assert await LinuxTray(bus_address=NOWHERE).host_problem() == "brak szyny sesji DBus"
    async with client(private_bus) as peer:
        await wait_until_names(peer, {"org.freedesktop.DBus", peer.bus.unique_name or ""})


async def test_underscore_label_doubled(private_bus: str) -> None:
    tray = make_tray(private_bus)
    tray.show(TrayState(icon=OK.icon, tooltip=OK.tooltip, lines=("snake_case: błąd",)))
    async with running(tray, private_bus) as peer:
        _, root = await peer.layout()
        assert labels(root)[0] == "snake__case: błąd"


# The published interfaces: StatusNotifierItem (freedesktop/KDE) and com.canonical.dbusmenu
# (libdbusmenu), as (in signature, out signature) per method, signature per signal and
# (signature, access) per property.
ITEM_SPEC = {
    "methods": {
        "Activate": ("ii", ""),
        "SecondaryActivate": ("ii", ""),
        "ContextMenu": ("ii", ""),
        "Scroll": ("is", ""),
    },
    "signals": {"NewIcon": "", "NewToolTip": "", "NewTitle": "", "NewStatus": "s"},
    "properties": {
        "Category": ("s", "read"),
        "Id": ("s", "read"),
        "Title": ("s", "read"),
        "Status": ("s", "read"),
        "IconName": ("s", "read"),
        "IconThemePath": ("s", "read"),
        "ToolTip": ("(sa(iiay)ss)", "read"),
        "ItemIsMenu": ("b", "read"),
        "Menu": ("o", "read"),
    },
}
MENU_SPEC = {
    "methods": {
        "GetLayout": ("iias", "u(ia{sv}av)"),
        "GetGroupProperties": ("aias", "a(ia{sv})"),
        "GetProperty": ("is", "v"),
        "Event": ("isvu", ""),
        "EventGroup": ("a(isvu)", "ai"),
        "AboutToShow": ("i", "b"),
        "AboutToShowGroup": ("ai", "aiai"),
    },
    "signals": {"LayoutUpdated": "ui", "ItemsPropertiesUpdated": "a(ia{sv})a(ias)"},
    "properties": {
        "Version": ("u", "read"),
        "TextDirection": ("s", "read"),
        "Status": ("s", "read"),
        "IconThemePath": ("as", "read"),
    },
}


def described(node: Node, name: str) -> dict[str, Any]:
    [interface] = [i for i in node.interfaces if i.name == name]
    return {
        "methods": {
            m.name: (
                "".join(str(a.signature) for a in m.in_args),
                "".join(str(a.signature) for a in m.out_args),
            )
            for m in interface.methods
        },
        "signals": {s.name: "".join(str(a.signature) for a in s.args) for s in interface.signals},
        "properties": {p.name: (p.signature, p.access.value) for p in interface.properties},
    }


async def test_introspection_matches_published_interfaces(private_bus: str) -> None:
    async with running(make_tray(private_bus), private_bus) as peer:
        item = await peer.bus.introspect(ITEM_NAME, ITEM_PATH)
        menu = await peer.bus.introspect(ITEM_NAME, MENU_PATH)
    assert described(item, ITEM_IFACE) == ITEM_SPEC
    assert described(menu, MENU_IFACE) == MENU_SPEC


async def test_linux_platform_has_tray(monkeypatch: pytest.MonkeyPatch, private_bus: str) -> None:
    monkeypatch.setattr(linux_platform_module, "LinuxTray", LinuxTray)
    platform = linux_platform(session_bus_address=private_bus)
    assert isinstance(platform.tray, LinuxTray)
    assert Capability.TrayIcon in platform.available()
    # Built on the session bus given to the platform.
    assert await platform.tray.host_problem() == NO_WATCHER
    assert linux_platform(tray=None).tray is None
