"""Media control on Linux (spec §7.13): MPRIS players on the session bus.

`LinuxMediaControl.watch` has its own session bus connection per player. It tracks the owner of
the name `org.mpris.MediaPlayer2.<player>` (`NameOwnerChanged`) and its `PropertiesChanged`, and
after every change reads the player state.
Track titles, artists and albums are content (§6): the module does not log them and does not
build error messages from them.
"""

import sys

assert sys.platform == "linux"

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus

from zerknij.core.preview import preview
from zerknij.platform.linux.dbus import (
    CALL_TIMEOUT_S,
    NAME_HAS_NO_OWNER,
    PROPERTIES_IFACE,
    DBusCallError,
    add_match,
    call,
    connect,
    get_property,
    name_owner,
    name_owner_rule,
    owner_change,
    wait_disconnected,
)
from zerknij.platform.media import (
    MediaCommand,
    MediaError,
    MediaReading,
    MediaStatus,
    Track,
)

MPRIS_PREFIX = "org.mpris.MediaPlayer2."
MPRIS_PATH = "/org/mpris/MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
ART_URL_MAX = 2048

SERVICE_UNKNOWN = "org.freedesktop.DBus.Error.ServiceUnknown"
NO_BUS = "DBus: brak szyny sesji"
DISCONNECTED = "DBus: rozłączono szynę sesji"
NO_ART = "Okładka: brak"

_STATUSES: dict[str, MediaStatus] = {"Playing": "playing", "Paused": "paused"}


def parse_status(value: object) -> MediaStatus:
    """`Playing` and `Paused`; anything else (also a non-string) is `stopped`."""
    if isinstance(value, str):
        return _STATUSES.get(value, "stopped")
    return "stopped"


def _unpack(value: object) -> object:
    return value.value if isinstance(value, Variant) else value


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return preview(value) or None


def _artist(value: object) -> str | None:
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, list | tuple):
        names = [item for item in value if isinstance(item, str) and item.strip()]
        return _text(", ".join(names)) if names else None
    return None


def _art_url(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > ART_URL_MAX:
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None
    return value


def parse_metadata(value: object) -> Track:
    """`Metadata` from MPRIS (`a{sv}`); `Variant` values are unpacked."""
    if not isinstance(value, dict):
        return Track(title=None, artist=None, album=None, art_url=None)
    fields = {key: _unpack(item) for key, item in value.items()}
    return Track(
        title=_text(fields.get("xesam:title")),
        artist=_artist(fields.get("xesam:artist")),
        album=_text(fields.get("xesam:album")),
        art_url=_art_url(fields.get("mpris:artUrl")),
    )


def properties_changed_rule(bus_name: str) -> str:
    """Rule for `PropertiesChanged` of one name's player interface."""
    return (
        f"type='signal',sender='{bus_name}',path='{MPRIS_PATH}',interface='{PROPERTIES_IFACE}',"
        f"member='PropertiesChanged',arg0='{PLAYER_IFACE}'"
    )


def is_player_change(msg: Message, owner: str | None) -> bool:
    """Whether this is a player `PropertiesChanged` from the current owner of the name.

    Match rules do not filter signals sent directly to us, so we check the sender ourselves.
    """
    return (
        owner is not None
        and msg.message_type == MessageType.SIGNAL
        and msg.sender == owner
        and msg.path == MPRIS_PATH
        and msg.interface == PROPERTIES_IFACE
        and msg.member == "PropertiesChanged"
        and msg.signature == "sa{sv}as"
        and msg.body[0] == PLAYER_IFACE
    )


async def read_player(
    bus: MessageBus, destination: str, *, timeout_s: float = CALL_TIMEOUT_S
) -> tuple[MediaStatus, Track]:
    """Player state and track; a DBus error is `DBusCallError`."""
    status = await get_property(
        bus, destination, MPRIS_PATH, PLAYER_IFACE, "PlaybackStatus", timeout_s=timeout_s
    )
    metadata = await get_property(
        bus, destination, MPRIS_PATH, PLAYER_IFACE, "Metadata", timeout_s=timeout_s
    )
    return parse_status(status), parse_metadata(metadata)


async def call_player(
    bus: MessageBus, destination: str, member: str, *, timeout_s: float = CALL_TIMEOUT_S
) -> None:
    """Calls a player interface method (`PlayPause`, `Next`, `Previous`)."""
    await call(
        bus,
        destination=destination,
        path=MPRIS_PATH,
        interface=PLAYER_IFACE,
        member=member,
        timeout_s=timeout_s,
    )


def _failure_message(exc: DBusCallError) -> str:
    if exc.name == "Disconnected":
        return DISCONNECTED
    return f"MPRIS: {exc.name}"


@dataclass
class _Watch:
    """State of one `watch`: its connection and the current owner of the player name."""

    bus: MessageBus
    bus_name: str
    owner: str | None = None
    owner_changes: int = 0
    wake: asyncio.Event = field(default_factory=asyncio.Event)

    def on_message(self, msg: Message) -> None:
        is_change, owner = owner_change(msg, self.bus_name)
        if is_change:
            self.owner_changes += 1
            self.owner = owner
            self.wake.set()
        elif is_player_change(msg, self.owner):
            self.wake.set()


class LinuxMediaControl:
    """`MediaControl` over MPRIS; `bus_address` is a test seam (`None`: the session bus)."""

    def __init__(
        self, *, bus_address: str | None = None, call_timeout_s: float = CALL_TIMEOUT_S
    ) -> None:
        self._bus_address = bus_address
        self._timeout_s = call_timeout_s
        # Running watches by player; commands go through their connection.
        self._watches: dict[str, _Watch] = {}

    async def watch(self, player: str, sink: Callable[[MediaReading | MediaError], None]) -> None:
        try:
            bus = await connect(self._bus_address, BusType.SESSION)
        except Exception:
            raise MediaError(NO_BUS) from None
        watch = _Watch(bus, MPRIS_PREFIX + player)
        self._watches[player] = watch
        tasks: list[asyncio.Task[None]] = []
        try:
            # Handler before `AddMatch` and `GetNameOwner`, so as not to lose a signal.
            bus.add_message_handler(watch.on_message)
            await self._subscribe(watch)
            tasks.append(asyncio.create_task(self._watch_disconnect(bus)))
            tasks.append(asyncio.create_task(self._loop(watch, sink)))
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            if self._watches.get(player) is watch:
                del self._watches[player]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            bus.disconnect()

    async def command(self, player: str, command: MediaCommand) -> None:
        """Through the connection of a running watch, otherwise through a connection of its own."""
        watch = self._watches.get(player)
        if watch is not None and watch.bus.connected:
            await self._command(watch.bus, MPRIS_PREFIX + player, command)
            return
        bus = await self._connect_once()
        try:
            await self._command(bus, MPRIS_PREFIX + player, command)
        finally:
            bus.disconnect()

    async def player_running(self, player: str) -> bool:
        bus = await self._connect_once()
        try:
            owner = await name_owner(bus, MPRIS_PREFIX + player, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            raise MediaError(_failure_message(exc)) from exc
        finally:
            bus.disconnect()
        return owner is not None

    async def art(self, art_url: str) -> tuple[bytes, str]:
        """MPRIS art is an http(s) address, so the platform holds none."""
        raise MediaError(NO_ART)

    async def _connect_once(self) -> MessageBus:
        try:
            return await asyncio.wait_for(
                connect(self._bus_address, BusType.SESSION), self._timeout_s
            )
        except Exception:
            raise MediaError(NO_BUS) from None

    async def _command(self, bus: MessageBus, bus_name: str, command: MediaCommand) -> None:
        try:
            await call_player(bus, bus_name, command, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            raise MediaError(exc.name) from exc

    async def _subscribe(self, watch: _Watch) -> None:
        try:
            for rule in (name_owner_rule(watch.bus_name), properties_changed_rule(watch.bus_name)):
                await add_match(watch.bus, rule, timeout_s=self._timeout_s)
            before = watch.owner_changes
            owner = await name_owner(watch.bus, watch.bus_name, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            raise MediaError(_failure_message(exc)) from exc
        if watch.owner_changes == before:
            watch.owner = owner
        watch.wake.set()  # first read (or reporting the absence of a player)

    @staticmethod
    async def _watch_disconnect(bus: MessageBus) -> None:
        await wait_disconnected(bus)
        raise MediaError(DISCONNECTED)

    async def _loop(self, watch: _Watch, sink: Callable[[MediaReading | MediaError], None]) -> None:
        """Reads one after another; signals arriving during a read give one further read."""
        while True:
            await watch.wake.wait()
            watch.wake.clear()
            await self._refresh(watch, sink)

    async def _refresh(
        self, watch: _Watch, sink: Callable[[MediaReading | MediaError], None]
    ) -> None:
        if watch.owner is None:
            sink(None)
            return
        try:
            reading = await read_player(watch.bus, watch.bus_name, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            if exc.name in (SERVICE_UNKNOWN, NAME_HAS_NO_OWNER):
                sink(None)
            elif exc.name == "Disconnected":
                raise MediaError(DISCONNECTED) from exc
            else:
                sink(MediaError(_failure_message(exc)))
            return
        sink(reading)
