"""Bus queries and monitor mode in `platform.linux.dbus` (Discord task D2), private bus."""

import asyncio
import os
from pathlib import Path

import pytest
from dbus_fast import BusType
from dbus_fast.aio import MessageBus

from tests.helpers.fake_dbus import start_private_bus
from tests.helpers.wait import wait_until
from zerknij.platform.linux import dbus as linux_dbus
from zerknij.platform.linux.dbus import (
    MONITORING_IFACE,
    DBusCallError,
    become_monitor,
    connect,
    connection_pid,
    list_names,
)

pytestmark = pytest.mark.linux_only


def test_monitoring_interface_name() -> None:
    assert MONITORING_IFACE == "org.freedesktop.DBus.Monitoring"


async def test_list_names_and_connection_pid(private_bus: str) -> None:
    bus = await MessageBus(bus_address=private_bus).connect()
    other = await MessageBus(bus_address=private_bus).connect()
    try:
        name = other.unique_name
        assert name is not None
        assert name in await list_names(bus)
        assert await connection_pid(bus, name) == os.getpid()
        other.disconnect()
        await wait_until(lambda: not other.connected, 1.0)
        for _ in range(100):  # the bus notices the socket closing after a moment
            if name not in await list_names(bus):
                break
        assert name not in await list_names(bus)
        assert await connection_pid(bus, name) is None
    finally:
        bus.disconnect()
        other.disconnect()


async def test_connection_pid_of_unknown_name_is_none(private_bus: str) -> None:
    bus = await MessageBus(bus_address=private_bus).connect()
    try:
        assert await connection_pid(bus, ":1.9999") is None
    finally:
        bus.disconnect()


async def test_become_monitor_denied_by_policy() -> None:
    async with start_private_bus(deny_monitor=True) as private:
        bus = await MessageBus(bus_address=private.address).connect()
        try:
            with pytest.raises(DBusCallError) as info:
                await become_monitor(bus, ["type='signal'"])
        finally:
            bus.disconnect()
    assert info.value.name == "org.freedesktop.DBus.Error.AccessDenied"


async def test_become_monitor_on_disconnected_bus_is_disconnected(private_bus: str) -> None:
    bus = await MessageBus(bus_address=private_bus).connect()
    bus.disconnect()
    await wait_until(lambda: not bus.connected, 1.0)
    with pytest.raises(DBusCallError) as info:
        await become_monitor(bus, [])
    assert info.value.name == "Disconnected"


async def test_cancelled_connect_disconnects_the_bus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    disconnected: list[MessageBus] = []

    class RecordingBus(MessageBus):
        def disconnect(self) -> None:
            disconnected.append(self)
            super().disconnect()

    monkeypatch.setattr(linux_dbus, "MessageBus", RecordingBus)

    # A server that accepts the connection and never answers the authentication.
    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while await reader.read(4096):
            pass
        writer.close()

    path = tmp_path / "silent.sock"
    server = await asyncio.start_unix_server(silent, path=str(path))
    try:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(connect(f"unix:path={path}", BusType.SESSION), 0.1)
        assert len(disconnected) == 1
    finally:
        server.close()
        await server.wait_closed()
