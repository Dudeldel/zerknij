"""Temat `media` (spec §7.13): odtwarzacz MPRIS z configu, domyślnie Spotify.

Źródło ma własne połączenie z szyną sesji. Śledzi właściciela nazwy
`org.mpris.MediaPlayer2.<player>` (`NameOwnerChanged`) i jego `PropertiesChanged`, a po każdej
zmianie czyta stan odtwarzacza.
Tytuły, wykonawcy i albumy są treścią (§6): nie trafiają do logów ani do komunikatów błędów.
"""

import asyncio
import contextlib

import structlog
from dbus_fast import BusType, Message
from dbus_fast.aio import MessageBus
from pydantic import BaseModel

from deskstation.config import MediaConfig
from deskstation.core.actions import ActionError
from deskstation.core.errors import SourceFailure
from deskstation.core.supervisor import EventSource, SourceContext
from deskstation.core.topics import ErrorKind
from deskstation.integrations.dbus_util import (
    CALL_TIMEOUT_S,
    NAME_HAS_NO_OWNER,
    DBusCallError,
    add_match,
    connect,
    name_owner,
    name_owner_rule,
    owner_change,
    wait_disconnected,
)
from deskstation.integrations.mpris import (
    MediaStatus,
    call_player,
    is_player_change,
    properties_changed_rule,
    read_player,
)

log = structlog.get_logger(__name__)

SERVICE_UNKNOWN = "org.freedesktop.DBus.Error.ServiceUnknown"
# Po błędzie odczytu (np. limit czasu) odtwarzacz może nie wysłać już żadnego sygnału.
RETRY_AFTER_ERROR_S = 5.0
DISCONNECTED = "DBus: rozłączono szynę sesji"


class MediaData(BaseModel):
    available: bool
    player: str
    status: MediaStatus
    title: str | None
    artist: str | None
    album: str | None
    art_url: str | None


def unavailable_data(player: str) -> MediaData:
    return MediaData(
        available=False,
        player=player,
        status="stopped",
        title=None,
        artist=None,
        album=None,
        art_url=None,
    )


class MediaSource(EventSource):
    topic = "media"

    def __init__(
        self,
        config: MediaConfig,
        *,
        bus_address: str | None = None,
        call_timeout_s: float = CALL_TIMEOUT_S,
    ) -> None:
        self._player = config.player
        self._bus_name = config.bus_name
        self._bus_address = bus_address
        self._timeout_s = call_timeout_s
        self._bus: MessageBus | None = None
        self._owner: str | None = None
        self._owner_changes = 0
        self._wake = asyncio.Event()
        self._last: MediaData | None = None
        self._failed = False
        self._announced: bool | None = None

    @property
    def player(self) -> str:
        return self._player

    async def run(self, ctx: SourceContext) -> None:
        self._owner = None
        self._owner_changes = 0
        self._wake = asyncio.Event()
        self._last = None
        self._failed = False
        self._announced = None
        try:
            bus = await connect(self._bus_address, BusType.SESSION)
        except Exception:
            raise SourceFailure(ErrorKind.UNAVAILABLE, "DBus: brak szyny sesji") from None
        self._bus = bus
        tasks: list[asyncio.Task[None]] = []
        try:
            # Handler przed `AddMatch` i `GetNameOwner`, żeby nie zgubić sygnału.
            bus.add_message_handler(self._on_message)
            await self._subscribe(bus)
            tasks.append(asyncio.create_task(self._watch_disconnect(bus)))
            tasks.append(asyncio.create_task(self._loop(ctx, bus)))
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            raise SourceFailure(ErrorKind.INTERNAL, "Obserwacja odtwarzacza zakończyła się")
        finally:
            self._bus = None
            self._owner = None
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            bus.disconnect()

    async def command(self, member: str) -> None:
        """Polecenie dla bieżącego właściciela nazwy odtwarzacza (akcje `media.*`)."""
        bus = self._bus
        if bus is None or self._owner is None or not bus.connected:
            raise ActionError("unavailable", f"Odtwarzacz {self._player} nie działa")
        try:
            await call_player(bus, self._bus_name, member, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            raise ActionError("failed", f"media: {exc.name}") from exc

    async def _subscribe(self, bus: MessageBus) -> None:
        try:
            for rule in (name_owner_rule(self._bus_name), properties_changed_rule(self._bus_name)):
                await add_match(bus, rule, timeout_s=self._timeout_s)
            before = self._owner_changes
            owner = await name_owner(bus, self._bus_name, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            raise self._failure(exc) from exc
        if self._owner_changes == before:
            self._owner = owner
        self._wake.set()  # pierwszy odczyt (albo publikacja braku odtwarzacza)

    def _on_message(self, msg: Message) -> None:
        is_change, owner = owner_change(msg, self._bus_name)
        if is_change:
            self._owner_changes += 1
            self._owner = owner
            self._wake.set()
        elif is_player_change(msg, self._owner):
            self._wake.set()

    @staticmethod
    def _failure(exc: DBusCallError) -> SourceFailure:
        if exc.name == "Disconnected":
            return SourceFailure(ErrorKind.UNAVAILABLE, DISCONNECTED)
        return SourceFailure(ErrorKind.UNAVAILABLE, f"MPRIS: {exc.name}")

    async def _watch_disconnect(self, bus: MessageBus) -> None:
        await wait_disconnected(bus)
        raise SourceFailure(ErrorKind.UNAVAILABLE, DISCONNECTED)

    async def _loop(self, ctx: SourceContext, bus: MessageBus) -> None:
        """Odczyty po kolei; sygnały z czasu odczytu dają jeden kolejny odczyt."""
        while True:
            timeout = RETRY_AFTER_ERROR_S if self._failed else None
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout)
            self._wake.clear()
            await self._refresh(ctx, bus)

    async def _refresh(self, ctx: SourceContext, bus: MessageBus) -> None:
        data: MediaData
        if self._owner is None:
            data = unavailable_data(self._player)
        else:
            try:
                status, track = await read_player(bus, self._bus_name, timeout_s=self._timeout_s)
            except DBusCallError as exc:
                if exc.name in (SERVICE_UNKNOWN, NAME_HAS_NO_OWNER):
                    data = unavailable_data(self._player)
                elif exc.name == "Disconnected":
                    raise self._failure(exc) from exc
                else:
                    self._failed = True
                    ctx.fail(ErrorKind.UNAVAILABLE, f"MPRIS: {exc.name}")
                    return
            else:
                data = MediaData(
                    available=True,
                    player=self._player,
                    status=status,
                    title=track.title,
                    artist=track.artist,
                    album=track.album,
                    art_url=track.art_url,
                )
        self._publish(ctx, data)

    def _publish(self, ctx: SourceContext, data: MediaData) -> None:
        if data == self._last and not self._failed:
            return
        self._last = data
        self._failed = False
        ctx.publish(data)
        if data.available != self._announced:
            self._announced = data.available
            log.info("media_player_changed", available=data.available)
