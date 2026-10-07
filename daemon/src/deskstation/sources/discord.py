"""Temat `discord` (spec daemona §7.17): powiadomienia aplikacji Discord z szyny sesji.

Źródło ma dwa połączenia z szyną sesji:
- **monitor** (`BecomeMonitor` z `MONITOR_RULES`) podsłuchuje `Notify`, `CloseNotification`,
  odpowiedzi serwera powiadomień, `LauncherEntry.Update` i `NameOwnerChanged`. Monitor niczego
  nie wysyła: szyna rozłącza monitor, który coś wyśle;
- **zapytania** (`ListNames`, `GetConnectionUnixProcessID`) do rozpoznania połączeń Discorda po
  `/proc/<pid>/comm`.

Logika (rozbiór `summary`, automat) jest w `discord_logic`. Nazwy rozmów, nadawcy i teksty są
prywatne: logi niosą tylko liczby, wartości logiczne i nazwy klas wyjątków.
"""

import asyncio
from collections.abc import Callable
from pathlib import Path

import structlog
from dbus_fast import BusType, Message, MessageType
from dbus_fast.aio import MessageBus

from deskstation.core.errors import SourceFailure
from deskstation.core.supervisor import EventSource, SourceContext
from deskstation.core.topics import ErrorKind
from deskstation.integrations.dbus_util import (
    CALL_TIMEOUT_S,
    DBusCallError,
    become_monitor,
    connect,
    connection_pid,
    list_names,
    wait_disconnected,
)
from deskstation.sources.discord_logic import (
    DISCORD_COMM,
    MONITOR_RULES,
    TOPIC,
    DiscordData,
    DiscordState,
    NameAppeared,
    decode,
)

log = structlog.get_logger(__name__)

DISCONNECTED = "DBus: rozłączono szynę sesji"
NO_BUS = "DBus: brak szyny sesji"
PROC = Path("/proc")

MonitorHandler = Callable[[Message], bool | None]


def read_comm(pid: int, *, proc: Path = PROC) -> str | None:
    """Nazwa procesu z `<proc>/<pid>/comm` bez końcowego `\\n`; `None`, gdy nie da się odczytać."""
    try:
        raw = (proc / str(pid) / "comm").read_bytes()
    except OSError:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text.removesuffix("\n")


def is_discord_pid(pid: int | None) -> bool:
    return pid is not None and read_comm(pid) == DISCORD_COMM


def monitor_handler(bus: MessageBus, sink: Callable[[Message], None]) -> MonitorHandler:
    """Handler połączenia monitora (ustalenie 3).

    Przepuszcza (`None`) tylko odpowiedzi i błędy adresowane do samego monitora (odpowiedź na
    `BecomeMonitor`). Każdą inną wiadomość oddaje do `sink` i zwraca `True`: inaczej dbus-fast
    odpowiedziałby na podsłuchane wywołanie, a szyna rozłącza monitor, który coś wysyła.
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


def monitor_failure(exc: DBusCallError) -> SourceFailure:
    if exc.name == "Disconnected":
        return SourceFailure(ErrorKind.UNAVAILABLE, DISCONNECTED)
    return SourceFailure(ErrorKind.UNAVAILABLE, f"DBus: odmowa monitora szyny ({exc.name})")


class DiscordSource(EventSource):
    topic = TOPIC
    # Lista żyje tylko w pamięci: po restarcie daemona pusta do następnej wiadomości.
    volatile = True

    def __init__(
        self,
        *,
        max_items: int,
        bus_address: str | None = None,
        call_timeout_s: float = CALL_TIMEOUT_S,
    ) -> None:
        self._max_items = max_items
        self._bus_address = bus_address
        self._timeout_s = call_timeout_s
        self._monitor: MessageBus | None = None
        self._queries: MessageBus | None = None

    async def run(self, ctx: SourceContext) -> None:
        # Restart (błąd, ponowne połączenie) zaczyna od pustego stanu (ustalenie 8).
        state = DiscordState(max_items=self._max_items)
        queue: asyncio.Queue[Message] = asyncio.Queue()
        buses: list[MessageBus] = []
        tasks: list[asyncio.Task[None]] = []
        try:
            for _ in range(2):
                try:
                    buses.append(await connect(self._bus_address, BusType.SESSION))
                except Exception:
                    raise SourceFailure(ErrorKind.UNAVAILABLE, NO_BUS) from None
            monitor, queries = buses
            self._monitor, self._queries = monitor, queries
            # Handler przed `BecomeMonitor`: od pierwszej podsłuchanej wiadomości nic nie ginie.
            monitor.add_message_handler(monitor_handler(monitor, queue.put_nowait))
            tasks.append(asyncio.create_task(self._serve(ctx, monitor, queries, queue, state)))
            tasks += [asyncio.create_task(self._watch_disconnect(bus)) for bus in buses]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            raise SourceFailure(ErrorKind.INTERNAL, "Monitor Discorda zakończył się")
        finally:
            self._monitor = self._queries = None
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for bus in buses:
                bus.disconnect()

    async def _watch_disconnect(self, bus: MessageBus) -> None:
        await wait_disconnected(bus)
        raise SourceFailure(ErrorKind.UNAVAILABLE, DISCONNECTED)

    async def _is_discord(self, queries: MessageBus, name: str) -> bool:
        """Czy połączenie `name` należy do procesu Discorda; zniknięte połączenie nim nie jest."""
        try:
            pid = await connection_pid(queries, name, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            if exc.name == "Disconnected":
                raise SourceFailure(ErrorKind.UNAVAILABLE, DISCONNECTED) from None
            return False
        return is_discord_pid(pid)

    async def _serve(
        self,
        ctx: SourceContext,
        monitor: MessageBus,
        queries: MessageBus,
        queue: asyncio.Queue[Message],
        state: DiscordState,
    ) -> None:
        """Kolejność startu z ustalenia 2, potem wiadomości monitora po kolei."""
        try:
            await become_monitor(monitor, MONITOR_RULES, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            raise monitor_failure(exc) from None
        try:
            names = await list_names(queries, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            if exc.name == "Disconnected":
                raise SourceFailure(ErrorKind.UNAVAILABLE, DISCONNECTED) from None
            raise SourceFailure(ErrorKind.UNAVAILABLE, f"DBus: {exc.name}") from None
        for name in names:
            if name.startswith(":") and await self._is_discord(queries, name):
                state.add_connection(name)
        log.info("discord_monitor_started", connections=len(state.connections))
        last = state.data()
        self._publish(ctx, last, None)
        while True:
            msg = await queue.get()
            try:
                changed = await self._handle(ctx, queries, state, msg)
            except SourceFailure:
                raise
            except Exception as exc:
                # Tylko nazwa klasy: komunikat wyjątku może nieść treść wiadomości.
                log.warning("discord_message_failed", error=type(exc).__name__)
                continue
            if not changed:
                continue
            data = state.data()
            if data != last:
                self._publish(ctx, data, last)
                last = data

    async def _handle(
        self, ctx: SourceContext, queries: MessageBus, state: DiscordState, msg: Message
    ) -> bool:
        """Obsługa jednej wiadomości monitora; `False`, gdy na pewno nic się nie zmieniło."""
        item = decode(msg)
        if item is None:
            return False
        if isinstance(item, NameAppeared):
            # Rozpoznanie przed kolejną wiadomością: pierwsze `Notify` nowego Discorda nie ginie.
            if item.name in state.connections or not await self._is_discord(queries, item.name):
                return False
            state.add_connection(item.name)
            return True
        new_item = state.apply(item, ctx.clock.now())
        if new_item is not None:
            ctx.emit("new_item", {"topic": TOPIC, "id": new_item.id, "title": new_item.title})
        return True

    @staticmethod
    def _publish(ctx: SourceContext, data: DiscordData, previous: DiscordData | None) -> None:
        ctx.publish(data)
        if previous is None or previous.running != data.running:
            log.info("discord_running", running=data.running)
