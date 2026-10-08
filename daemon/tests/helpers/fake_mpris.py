"""Atrapa odtwarzacza MPRIS na prywatnej szynie DBus (M7, zadanie 2)."""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

import pytest
from dbus_fast import DBusError, Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.annotations import DBusSignature, DBusStr
from dbus_fast.constants import PropertyAccess
from dbus_fast.service import ServiceInterface, dbus_method, dbus_property

from deskstation.integrations.dbus_util import wait_disconnected
from deskstation.integrations.mpris import MPRIS_PATH, PLAYER_IFACE

PLAYER_NAME = "org.mpris.MediaPlayer2.testplayer"
MetadataMap = Annotated[dict[str, Variant], DBusSignature("a{sv}")]


def track_metadata(
    title: str = "Tytuł",
    artist: list[str] | None = None,
    album: str = "Album",
    art_url: str = "https://i.example.invalid/a.jpg",
) -> dict[str, Variant]:
    return {
        "xesam:title": Variant("s", title),
        "xesam:artist": Variant("as", ["A", "B"] if artist is None else artist),
        "xesam:album": Variant("s", album),
        "mpris:artUrl": Variant("s", art_url),
    }


class FakePlayer(ServiceInterface):
    def __init__(self) -> None:
        super().__init__(PLAYER_IFACE)
        self._status = "Stopped"
        self._metadata: dict[str, Variant] = {}
        self.calls: list[str] = []
        self.fail_with: str | None = None
        self.fail_reads_with: str | None = None  # błąd DBus przy odczycie właściwości
        self.reads = 0  # odczyty właściwości (`Properties.Get`)
        self.read_delay = 0.0  # opóźnienie odpowiedzi na `Properties.Get` (s)
        self._replies: set[asyncio.Task[None]] = set()

    def _read(self) -> None:
        self.reads += 1
        if self.fail_reads_with is not None:
            raise DBusError(self.fail_reads_with, "SEKRET")

    @dbus_property(access=PropertyAccess.READ)
    def PlaybackStatus(self) -> DBusStr:
        self._read()
        return self._status

    @dbus_property(access=PropertyAccess.READ)
    def Metadata(self) -> MetadataMap:
        self._read()
        return self._metadata

    def intercept(self, bus: MessageBus, msg: Message) -> bool:
        """Przy `read_delay` > 0 odpowiada na `Properties.Get` interfejsu z opóźnieniem."""
        if (
            self.read_delay <= 0
            or msg.message_type != MessageType.METHOD_CALL
            or msg.path != MPRIS_PATH
            or msg.interface != "org.freedesktop.DBus.Properties"
            or msg.member != "Get"
            or msg.body[:1] != [PLAYER_IFACE]
        ):
            return False
        self.reads += 1
        if msg.body[1] == "PlaybackStatus":
            value = Variant("s", self._status)
        else:
            value = Variant("a{sv}", self._metadata)
        task = asyncio.create_task(
            self._reply_later(bus, Message.new_method_return(msg, "v", [value]))
        )
        self._replies.add(task)
        task.add_done_callback(self._replies.discard)
        return True

    async def _reply_later(self, bus: MessageBus, reply: Message) -> None:
        await asyncio.sleep(self.read_delay)
        if bus.connected:
            await bus.send(reply)

    def _call(self, member: str) -> None:
        self.calls.append(member)
        if self.fail_with is not None:
            raise DBusError(self.fail_with, "SEKRET")

    @dbus_method()
    def PlayPause(self) -> None:
        self._call("PlayPause")

    @dbus_method()
    def Next(self) -> None:
        self._call("Next")

    @dbus_method()
    def Previous(self) -> None:
        self._call("Previous")

    def set(self, *, status: str | None = None, metadata: dict[str, Variant] | None = None) -> None:
        """Zmienia stan i emituje `PropertiesChanged`."""
        changed: dict[str, object] = {}
        if status is not None:
            self._status = status
            changed["PlaybackStatus"] = status
        if metadata is not None:
            self._metadata = metadata
            changed["Metadata"] = metadata
        self.emit_properties_changed(changed)


@dataclass
class PlayerHandle:
    bus: MessageBus
    player: FakePlayer
    name: str

    async def quit(self) -> None:
        """Rozłącza odtwarzacz (nazwa traci właściciela) i odbiera wynik rozłączenia."""
        for task in list(self.player._replies):
            task.cancel()
        if self.bus.connected:
            self.bus.disconnect()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(wait_disconnected(self.bus), 1.0)


async def export_player(
    address: str,
    name: str = PLAYER_NAME,
    *,
    status: str = "Stopped",
    metadata: dict[str, Variant] | None = None,
) -> PlayerHandle:
    bus = await MessageBus(bus_address=address).connect()
    player = FakePlayer()
    player._status = status
    player._metadata = metadata or {}
    bus.export(MPRIS_PATH, player)
    bus.add_message_handler(lambda msg: player.intercept(bus, msg))
    await bus.request_name(name)
    return PlayerHandle(bus, player, name)


ExportPlayer = Callable[..., Awaitable[PlayerHandle]]


@pytest.fixture
async def players(private_bus: str) -> AsyncIterator[ExportPlayer]:
    """Eksport atrapy odtwarzacza na prywatnej szynie; wszystkie są rozłączane po teście."""
    handles: list[PlayerHandle] = []

    async def export(
        name: str = PLAYER_NAME,
        *,
        status: str = "Stopped",
        metadata: dict[str, Variant] | None = None,
    ) -> PlayerHandle:
        handle = await export_player(private_bus, name, status=status, metadata=metadata)
        handles.append(handle)
        return handle

    yield export
    for handle in handles:
        await handle.quit()
