"""Zapytania do szyny i tryb monitora w `dbus_util` (zadanie D2 Discorda), prywatna szyna."""

import os

import pytest
from dbus_fast.aio import MessageBus

from deskstation.integrations.dbus_util import (
    MONITORING_IFACE,
    DBusCallError,
    become_monitor,
    connection_pid,
    list_names,
)
from tests.helpers.fake_dbus import start_private_bus
from tests.helpers.wait import wait_until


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
        for _ in range(100):  # szyna zauważa zamknięcie gniazda po chwili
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
