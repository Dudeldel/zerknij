"""`LinuxNotificationMonitor`: decoding of monitor messages, process names and the capability
calls on a private bus (names and texts are fictitious).

Watching with the Discord stand-in is also covered through `DiscordSource` in
`tests/sources/test_discord.py`.
"""

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import structlog
from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus

from tests.helpers.fake_dbus import (
    FakeDiscordApp,
    PrivateBus,
    export_notifications,
    start_private_bus,
)
from tests.helpers.wait import wait_until
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux import notifications as linux_notifications
from zerknij.platform.linux.notifications import (
    LAUNCHER_ENTRY,
    MONITOR_RULES,
    NOTIFICATIONS,
    LinuxNotificationMonitor,
    decode,
    read_comm,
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
    NotificationMonitor,
    NotificationMonitorError,
    NotifyCall,
    NotifyReply,
)

pytestmark = pytest.mark.linux_only

APP_URI = "application://discord_discord"
MISSING_BUS = "unix:path=/nonexistent/zerknij-notifications-bus"
ACCESS_DENIED = "org.freedesktop.DBus.Error.AccessDenied"
READY = "ready"


def test_constants() -> None:
    assert NOTIFICATIONS == "org.freedesktop.Notifications"
    assert LAUNCHER_ENTRY == "com.canonical.Unity.LauncherEntry"
    assert linux_notifications.PROC == Path("/proc")
    assert MONITOR_RULES == (
        "type='method_call',interface='org.freedesktop.Notifications',member='Notify'",
        "type='method_call',interface='org.freedesktop.Notifications',member='CloseNotification'",
        "type='method_return',sender='org.freedesktop.Notifications'",
        "type='signal',interface='com.canonical.Unity.LauncherEntry',member='Update'",
        "type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',"
        "member='NameOwnerChanged'",
    )
    assert (NO_BUS, DISCONNECTED, DENIED, BUS_ERROR) == (
        "no_bus",
        "disconnected",
        "denied",
        "bus_error",
    )


# --- decode ---


def notify(
    *,
    sender: str | None = ":1.50",
    serial: int = 7,
    replaces: int = 0,
    summary: str = "S",
    body: str = "B",
    signature: str = "susssasa{sv}i",
    interface: str = NOTIFICATIONS,
    member: str = "Notify",
    args: list[object] | None = None,
) -> Message:
    values: list[object] = (
        args
        if args is not None
        else ["Discord", replaces, "", summary, body, [], {"image-data": Variant("i", 1)}, -1]
    )
    return Message(
        destination=NOTIFICATIONS,
        path="/org/freedesktop/Notifications",
        interface=interface,
        member=member,
        signature=signature,
        body=values,
        sender=sender,
        serial=serial,
    )


def launcher_entry(body: dict[str, Variant], *, sender: str | None = ":1.50") -> Message:
    return Message(
        path="/com/canonical/unity/launcherentry/1",
        interface=LAUNCHER_ENTRY,
        member="Update",
        message_type=MessageType.SIGNAL,
        signature="sa{sv}",
        body=[APP_URI, body],
        sender=sender,
    )


def owner_changed(
    name: str, old: str, new: str, *, sender: str | None = "org.freedesktop.DBus"
) -> Message:
    return Message(
        path="/org/freedesktop/DBus",
        interface="org.freedesktop.DBus",
        member="NameOwnerChanged",
        message_type=MessageType.SIGNAL,
        signature="sss",
        body=[name, old, new],
        sender=sender,
    )


def test_decode_notify() -> None:
    assert decode(notify(serial=10, replaces=1454, summary="Jan", body="Cześć")) == NotifyCall(
        ":1.50", 10, 1454, "Jan", "Cześć"
    )


def test_decode_close_notification() -> None:
    msg = notify(member="CloseNotification", signature="u", args=[1454])
    assert decode(msg) == CloseCall(":1.50", 1454)


def test_decode_method_return() -> None:
    msg = Message(
        message_type=MessageType.METHOD_RETURN,
        reply_serial=10,
        destination=":1.50",
        signature="u",
        body=[1454],
        sender=":1.7",
    )
    assert decode(msg) == NotifyReply(":1.50", 10, 1454)


def test_decode_method_return_without_destination_is_none() -> None:
    msg = Message(message_type=MessageType.METHOD_RETURN, reply_serial=10, signature="u", body=[1])
    assert decode(msg) is None


def test_decode_launcher_entry() -> None:
    body = {"count": Variant("x", 3), "count-visible": Variant("b", True)}
    assert decode(launcher_entry(body)) == LauncherUpdate(":1.50", APP_URI, 3)


def test_decode_launcher_entry_variants() -> None:
    hidden = {"count": Variant("x", 3), "count-visible": Variant("b", False)}
    assert decode(launcher_entry(hidden)) == LauncherUpdate(":1.50", APP_URI, 0)
    assert decode(launcher_entry({"count": Variant("x", -2)})) == LauncherUpdate(
        ":1.50", APP_URI, 0
    )
    assert decode(launcher_entry({"count": Variant("i", 4)})) == LauncherUpdate(":1.50", APP_URI, 4)
    for bad in (
        {"count": Variant("s", "3")},
        {"count": Variant("b", True)},
        {"count-visible": Variant("b", True)},
        {},
    ):
        assert decode(launcher_entry(bad)) is None
    assert decode(
        launcher_entry({"count": Variant("x", 3), "count-visible": Variant("s", "x")})
    ) == (LauncherUpdate(":1.50", APP_URI, 3))


def test_decode_name_owner_changed() -> None:
    assert decode(owner_changed(":1.9", "", ":1.9")) == NameAppeared(":1.9")
    assert decode(owner_changed(":1.9", ":1.9", "")) == NameVanished(":1.9")
    assert decode(owner_changed(":1.9", ":1.8", ":1.9")) is None
    assert decode(owner_changed(":1.9", "", "")) is None


def test_decode_name_owner_changed_rejects_impostors_and_well_known_names() -> None:
    assert decode(owner_changed(":1.9", "", ":1.9", sender=":1.9")) is None
    assert decode(owner_changed(":1.9", "", ":1.9", sender=None)) is None
    assert decode(owner_changed("org.example.X", "", ":1.9")) is None
    assert decode(owner_changed("org.example.X", ":1.9", "")) is None


def test_decode_ignores_everything_else() -> None:
    assert decode(notify(signature="s", args=["x"])) is None
    assert decode(notify(sender=None)) is None
    assert decode(notify(interface="org.example.Other")) is None
    assert decode(notify(member="GetCapabilities", signature="", args=[])) is None
    assert decode(notify(member="CloseNotification", signature="s", args=["1"])) is None
    wrong = Message(
        message_type=MessageType.METHOD_RETURN,
        reply_serial=1,
        destination=":1.50",
        signature="s",
        body=["x"],
    )
    assert decode(wrong) is None
    other_signal = Message(
        path="/x",
        interface=LAUNCHER_ENTRY,
        member="Other",
        message_type=MessageType.SIGNAL,
        signature="sa{sv}",
        body=[APP_URI, {}],
        sender=":1.50",
    )
    assert decode(other_signal) is None


def test_decode_survives_wrong_body_types() -> None:
    bad_notify = notify(args=["Discord", "0", "", 5, None, [], {}, -1])
    assert decode(bad_notify) is None
    bad_close = notify(member="CloseNotification", signature="u", args=["x"])
    assert decode(bad_close) is None
    short = notify(args=["Discord"])
    assert decode(short) is None
    bad_entry = Message(
        path="/x",
        interface=LAUNCHER_ENTRY,
        member="Update",
        message_type=MessageType.SIGNAL,
        signature="sa{sv}",
        body=[1, "x"],
        sender=":1.50",
    )
    assert decode(bad_entry) is None
    bad_owner = Message(
        path="/org/freedesktop/DBus",
        interface="org.freedesktop.DBus",
        member="NameOwnerChanged",
        message_type=MessageType.SIGNAL,
        signature="sss",
        body=[1, 2, 3],
        sender="org.freedesktop.DBus",
    )
    assert decode(bad_owner) is None


def test_decode_never_logs() -> None:
    with structlog.testing.capture_logs() as logs:
        decode(notify(summary="tajny-nadawca-xyz", body="tajny-tekst-xyz"))
        decode(notify(summary="tajny-nadawca-xyz", body="tajny-tekst-xyz", args=["x"]))
    assert logs == []


# --- process names ---


def test_read_comm(tmp_path: Path) -> None:
    (tmp_path / "10").mkdir()
    (tmp_path / "10" / "comm").write_bytes(b"Discord\n")
    (tmp_path / "11").mkdir()
    (tmp_path / "11" / "comm").write_bytes(b"\xff\xfeDiscord\n")
    assert read_comm(10, proc=tmp_path) == "Discord"
    assert read_comm(12, proc=tmp_path) is None
    assert read_comm(11, proc=tmp_path) is None


def test_read_comm_of_own_process_is_not_discord() -> None:
    assert read_comm(os.getpid()) not in (None, "Discord")


@pytest.fixture
async def bus() -> AsyncIterator[PrivateBus]:
    """A private bus with a fake notification server."""
    async with start_private_bus() as private:
        await export_notifications(private.address)
        yield private


async def test_fake_app_process_is_discord(bus: PrivateBus) -> None:
    monitor = LinuxNotificationMonitor(bus_address=bus.address)
    async with FakeDiscordApp() as app:
        await app.start(bus.address)
        assert read_comm(app.pid) == "Discord"
        assert await monitor.process_name(app.name) == "Discord"


async def test_process_name_reads_the_given_proc(bus: PrivateBus, tmp_path: Path) -> None:
    (tmp_path / str(os.getpid())).mkdir()
    (tmp_path / str(os.getpid()) / "comm").write_bytes(b"Udawany\n")
    monitor = LinuxNotificationMonitor(bus_address=bus.address, proc=tmp_path)
    client = await MessageBus(bus_address=bus.address).connect()
    try:
        assert client.unique_name is not None
        assert await monitor.process_name(client.unique_name) == "Udawany"
    finally:
        client.disconnect()


async def test_process_name_of_vanished_connection_is_none(bus: PrivateBus) -> None:
    monitor = LinuxNotificationMonitor(bus_address=bus.address)
    assert await monitor.process_name(":1.9999") is None


async def test_process_name_without_bus_is_no_bus() -> None:
    monitor = LinuxNotificationMonitor(bus_address=MISSING_BUS)
    with pytest.raises(NotificationMonitorError) as info:
        await monitor.process_name(":1.1")
    assert (info.value.kind, info.value.message) == (NO_BUS, "DBus: brak szyny sesji")


async def test_process_name_connect_times_out_as_no_bus(tmp_path: Path) -> None:
    # A server that accepts the connection and never answers the authentication.
    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while await reader.read(4096):
            pass
        writer.close()

    path = tmp_path / "silent.sock"
    server = await asyncio.start_unix_server(silent, path=str(path))
    try:
        monitor = LinuxNotificationMonitor(bus_address=f"unix:path={path}", call_timeout_s=0.1)
        with pytest.raises(NotificationMonitorError) as info:
            await asyncio.wait_for(monitor.process_name(":1.1"), 2.0)
        assert info.value.kind == NO_BUS
    finally:
        server.close()
        await server.wait_closed()


# --- watch ---


@contextlib.asynccontextmanager
async def watching(
    monitor: LinuxNotificationMonitor,
) -> AsyncIterator[tuple[list[NotificationInput | str], asyncio.Task[None]]]:
    seen: list[NotificationInput | str] = []
    task = asyncio.create_task(monitor.watch(seen.append, ready=lambda: seen.append(READY)))
    try:
        yield seen, task
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, NotificationMonitorError):
            await task


async def test_watch_reports_startup_connections_then_ready_then_live(bus: PrivateBus) -> None:
    monitor = LinuxNotificationMonitor(bus_address=bus.address)
    async with FakeDiscordApp() as app:
        await app.start(bus.address)
        async with watching(monitor) as (seen, _task):
            await wait_until(lambda: READY in seen, 2.0)
            startup = seen[: seen.index(READY)]
            assert NameAppeared(app.name) in startup
            assert all(isinstance(item, NameAppeared) for item in startup)
            # During `watch` the queries connection answers.
            assert await monitor.process_name(app.name) == "Discord"
            await app.notify("⁨Jan⁩", "Cześć")
            await wait_until(lambda: any(isinstance(item, NotifyReply) for item in seen), 2.0)
            live = seen[seen.index(READY) + 1 :]
            calls = [item for item in live if isinstance(item, NotifyCall)]
            assert [(call.sender, call.summary, call.body) for call in calls] == [
                (app.name, "⁨Jan⁩", "Cześć")
            ]
            await app.stop()
            await wait_until(lambda: NameVanished(app.name) in seen, 2.0)


async def test_watch_reports_ready_without_connections_to_report() -> None:
    async with start_private_bus() as private:
        monitor = LinuxNotificationMonitor(bus_address=private.address)
        async with watching(monitor) as (seen, _task):
            await wait_until(lambda: READY in seen, 2.0)
            assert seen.count(READY) == 1


async def test_second_concurrent_watch_is_refused(bus: PrivateBus) -> None:
    monitor = LinuxNotificationMonitor(bus_address=bus.address)
    async with watching(monitor) as (seen, task):
        await wait_until(lambda: READY in seen, 2.0)
        with pytest.raises(RuntimeError):
            await monitor.watch(lambda _item: None)
        # The refused call leaves the running watch and its queries connection alone.
        assert not task.done()
        assert await monitor.process_name(":1.9999") is None
    # After the first watch ends, a new one may start.
    async with watching(monitor) as (seen, _task):
        await wait_until(lambda: READY in seen, 2.0)


async def test_watch_without_ready_callback(bus: PrivateBus) -> None:
    monitor = LinuxNotificationMonitor(bus_address=bus.address)
    seen: list[NotificationInput] = []
    task = asyncio.create_task(monitor.watch(seen.append))
    try:
        await wait_until(lambda: any(isinstance(item, NameAppeared) for item in seen), 2.0)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def test_watch_denied_monitor() -> None:
    async with start_private_bus(deny_monitor=True) as private:
        monitor = LinuxNotificationMonitor(bus_address=private.address)
        with pytest.raises(NotificationMonitorError) as info:
            await asyncio.wait_for(monitor.watch(lambda _item: None), 2.0)
    assert info.value.kind == DENIED
    assert info.value.detail == ACCESS_DENIED
    assert info.value.message == f"DBus: odmowa monitora szyny ({ACCESS_DENIED})"


async def test_watch_without_bus_is_no_bus() -> None:
    monitor = LinuxNotificationMonitor(bus_address=MISSING_BUS)
    with pytest.raises(NotificationMonitorError) as info:
        await asyncio.wait_for(monitor.watch(lambda _item: None), 2.0)
    assert (info.value.kind, info.value.message, info.value.detail) == (
        NO_BUS,
        "DBus: brak szyny sesji",
        "",
    )


async def test_watch_killed_bus_is_disconnected() -> None:
    async with start_private_bus() as private:
        monitor = LinuxNotificationMonitor(bus_address=private.address)
        async with watching(monitor) as (seen, task):
            await wait_until(lambda: READY in seen, 2.0)
            private.kill()
            with pytest.raises(NotificationMonitorError) as info:
                await asyncio.wait_for(task, 2.0)
    assert (info.value.kind, info.value.message) == (DISCONNECTED, "DBus: rozłączono szynę sesji")


# --- app_running ---


async def test_app_running(bus: PrivateBus) -> None:
    monitor = LinuxNotificationMonitor(bus_address=bus.address)
    assert await monitor.app_running("Discord") is False
    async with FakeDiscordApp() as app:
        await app.start(bus.address)
        assert await monitor.app_running("Discord") is True


async def test_app_running_denied_monitor() -> None:
    async with start_private_bus(deny_monitor=True) as private:
        monitor = LinuxNotificationMonitor(bus_address=private.address)
        with pytest.raises(NotificationMonitorError) as info:
            await monitor.app_running("Discord")
    assert (info.value.kind, info.value.detail) == (DENIED, ACCESS_DENIED)


async def test_app_running_without_bus_is_no_bus() -> None:
    monitor = LinuxNotificationMonitor(bus_address=MISSING_BUS)
    with pytest.raises(NotificationMonitorError) as info:
        await monitor.app_running("Discord")
    assert info.value.kind == NO_BUS


# --- platform ---


def test_linux_platform_has_notification_monitor() -> None:
    notifications: NotificationMonitor | None = linux_platform().notifications
    assert isinstance(notifications, LinuxNotificationMonitor)


async def test_linux_platform_passes_the_session_bus_to_notifications(bus: PrivateBus) -> None:
    notifications = linux_platform(session_bus_address=bus.address).notifications
    assert notifications is not None
    assert await notifications.app_running("Discord") is False
