"""Temat `session` (spec §7.1): blokada, uśpienie, wylogowanie.

Źródła: `LockedHint` z logind (główne, szyna systemowa), `org.gnome.ScreenSaver.ActiveChanged`
(zapasowe, szyna sesji) i odpytywanie obu co 2 s jako siatka bezpieczeństwa.

Fail-closed (spec §6), czyli żadna awaria ani wyścig nie daje `active`:
- każde źródło ma własną pętlę, więc zawieszenie jednego nie wstrzymuje drugiego;
- odczyt, w trakcie którego przyszedł sygnał tego samego wejścia, jest odrzucany;
- utrata źródła (błąd, limit czasu, zerwana szyna, restart) nie zdejmuje zgłoszonej blokady;
- sygnały są przyjmowane tylko od bieżącego właściciela nazwy usługi i z właściwej ścieżki.
"""

import asyncio
import os
from collections import Counter
from collections.abc import Callable, Coroutine
from typing import Any

import structlog
from dbus_fast import BusType, Message, MessageType
from dbus_fast.aio import MessageBus

from deskstation.core.clock import Clock
from deskstation.core.errors import SourceFailure
from deskstation.core.supervisor import EventSource, SourceContext
from deskstation.core.topics import ErrorKind
from deskstation.integrations import gnome_screensaver, logind
from deskstation.integrations.dbus_util import (
    CALL_TIMEOUT_S,
    PROPERTIES_IFACE,
    DBusCallError,
    add_match,
    connect,
    name_owner,
    name_owner_rule,
    owner_change,
    wait_disconnected,
)
from deskstation.sources.session_logic import SessionStateName, SessionTracker

log = structlog.get_logger(__name__)

POLL_S = 2.0
RESOLVE_RETRY_S = 5.0
LOCKISH = frozenset({SessionStateName.LOCKED, SessionStateName.SUSPENDING})
OK = "ok"
UNAVAILABLE = "unavailable"
# Źródło wykrywania (klucz `detection_status`) i zasilane przez nie wejście automatu.
LOCK_INPUT = {"logind": "logind_locked", "gnome": "gnome_active"}
MANAGER_FLAGS = {"sleeping": "PreparingForSleep", "shutting_down": "PreparingForShutdown"}


LOCK_PREFIX = "Blokada ekranu"


class SessionLockError(Exception):
    """Nieudana blokada ekranu; komunikat tylko ze stałych (nazwa błędu DBus, bez jego treści)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def after_loss(value: bool | None) -> bool | None:
    """Wejście blokady po utracie źródła (błąd, limit czasu, zerwana szyna, restart).

    Zgłoszona blokada zostaje: zdjąć ją może tylko jawne `false` od tego samego źródła.
    Brak blokady staje się niewiadomą (`None`, źródło pomijane), co nigdy nie daje `active`.
    """
    return True if value else None


class SessionSource(EventSource):
    topic = "session"

    def __init__(
        self,
        clock: Clock,
        *,
        uid: int | None = None,
        system_bus_address: str | None = None,
        session_bus_address: str | None = None,
        poll_s: float = POLL_S,
        resolve_retry_s: float = RESOLVE_RETRY_S,
        call_timeout_s: float = CALL_TIMEOUT_S,
    ) -> None:
        self._uid = os.getuid() if uid is None else uid
        self._system_address = system_bus_address
        self._session_address = session_bus_address
        self._poll_s = poll_s
        self._resolve_retry_s = resolve_retry_s
        self._timeout_s = call_timeout_s
        self._tracker = SessionTracker(clock)
        self._ctx: SourceContext | None = None
        self._session_path: str | None = None
        # Zaufany nadawca sygnałów usługi: unikalna nazwa połączenia, które ma jej nazwę.
        self._owners: dict[str, str | None] = {}
        # Liczniki sygnałów per wejście automatu i per nazwa usługi: odczyt, w trakcie którego
        # przyszedł sygnał, jest odrzucany (inaczej stary odczyt mógłby „odblokować” sesję).
        self._signals: Counter[str] = Counter()
        self._detection = {"logind": UNAVAILABLE, "gnome": UNAVAILABLE}
        self._errors: dict[str, str | None] = {}

    def detection_status(self) -> dict[str, str]:
        return dict(self._detection)

    def mark_logging_out(self) -> None:
        self._apply(logged_out=True)

    async def lock(self) -> None:
        """Blokuje sesję graficzną przez logind (`Session.Lock`) na osobnym połączeniu.

        Stan `locked` przychodzi potem zwykłą drogą (`LockedHint`, `ActiveChanged`).
        """
        try:
            bus = await connect(self._system_address, BusType.SYSTEM)
        except (OSError, ValueError) as exc:
            raise SessionLockError(f"{LOCK_PREFIX}: logind ({type(exc).__name__})") from exc
        try:
            path = await logind.resolve_graphical_session(bus, self._uid, timeout_s=self._timeout_s)
            if path is None:
                raise SessionLockError(f"{LOCK_PREFIX}: brak sesji graficznej")
            await logind.lock_session(bus, path, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            raise SessionLockError(f"{LOCK_PREFIX}: logind ({exc.name})") from exc
        finally:
            bus.disconnect()
        log.info("session_lock_requested")

    async def run(self, ctx: SourceContext) -> None:
        self._ctx = ctx
        self._session_path = None
        self._owners = {logind.LOGIND: None, gnome_screensaver.NAME: None}
        self._detection = {"logind": UNAVAILABLE, "gnome": UNAVAILABLE}
        self._errors = {}
        inputs = self._tracker.inputs
        changed = self._apply(
            logind_locked=after_loss(inputs.logind_locked),
            gnome_active=after_loss(inputs.gnome_active),
        )
        if not changed:
            ctx.publish(self._tracker.data())  # po awarii temat jest `stale`
        system: MessageBus | None = None
        session: MessageBus | None = None
        tasks: list[asyncio.Task[None]] = []
        try:
            system = await self._try_connect(self._system_address, BusType.SYSTEM, "logind")
            session = await self._try_connect(self._session_address, BusType.SESSION, "gnome")
            if system is None and session is None:
                raise SourceFailure(ErrorKind.UNAVAILABLE, "Brak połączenia z szyną DBus")
            # Osobne pętle: zawieszenie jednej usługi nie wstrzymuje drugiej ani wykrycia
            # zerwanej szyny.
            if system is not None:
                tasks.append(asyncio.create_task(self._watch_logind(system)))
                tasks.append(asyncio.create_task(self._watch_disconnect(system, "logind")))
            if session is not None:
                tasks.append(asyncio.create_task(self._watch_gnome(session)))
                tasks.append(asyncio.create_task(self._watch_disconnect(session, "gnome")))
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            raise SourceFailure(ErrorKind.INTERNAL, "Obserwacja sesji zakończyła się")
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for bus in (system, session):
                if bus is not None:
                    bus.disconnect()

    async def _try_connect(
        self, address: str | None, bus_type: BusType, source: str
    ) -> MessageBus | None:
        try:
            return await connect(address, bus_type)
        except Exception as exc:
            self._report(source, f"brak połączenia z szyną: {type(exc).__name__}: {exc}")
            return None

    async def _watch_disconnect(self, bus: MessageBus, source: str) -> None:
        """Zerwana szyna: od razu utrata źródła i restart, bez czekania na odpytanie."""
        await wait_disconnected(bus)
        self._lose(source, "Disconnected")
        raise SourceFailure(ErrorKind.UNAVAILABLE, "Utracono połączenie z DBus")

    async def _subscribe(
        self,
        bus: MessageBus,
        service: str,
        handler: Callable[[Message], None],
        rules: tuple[str, ...],
    ) -> None:
        """Nasłuch sygnałów usługi i jej bieżący właściciel (zaufany nadawca)."""
        bus.add_message_handler(handler)
        try:
            for rule in (name_owner_rule(service), *rules):
                await add_match(bus, rule, timeout_s=self._timeout_s)
            before = self._signals[service]
            owner = await name_owner(bus, service, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            raise SourceFailure(
                ErrorKind.UNAVAILABLE, f"Nie udało się zasubskrybować {service} ({exc.name})"
            ) from exc
        if self._signals[service] == before:
            self._owners[service] = owner

    async def _watch_logind(self, bus: MessageBus) -> None:
        await self._subscribe(
            bus,
            logind.LOGIND,
            self._on_system_message,
            (logind.MANAGER_RULE, logind.SESSION_PROPERTIES_RULE),
        )
        await self._read_manager_flags(bus)
        path: str | None = None
        while True:
            if path is None:
                path = await self._resolve(bus)
                if path is None:
                    await asyncio.sleep(self._resolve_retry_s)
                    continue
            if not await self._poll("logind", logind.locked_hint(bus, path, timeout_s=None)):
                path = None  # po błędzie odczytu sesja jest wyszukiwana ponownie
            await asyncio.sleep(self._poll_s)

    async def _watch_gnome(self, bus: MessageBus) -> None:
        await self._subscribe(
            bus,
            gnome_screensaver.NAME,
            self._on_session_message,
            (gnome_screensaver.ACTIVE_CHANGED_RULE,),
        )
        while True:
            await self._poll("gnome", gnome_screensaver.get_active(bus, timeout_s=None))
            await asyncio.sleep(self._poll_s)

    async def _resolve(self, bus: MessageBus) -> str | None:
        try:
            path = await logind.resolve_graphical_session(bus, self._uid, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            self._lose("logind", str(exc))
            return None
        if path is None:
            self._lose("logind", f"brak sesji graficznej użytkownika {self._uid}")
            return None
        if path != self._session_path:
            log.info("logind_session_resolved", path=path)
        self._session_path = path
        return path

    async def _read_manager_flags(self, bus: MessageBus) -> None:
        """Uśpienie i zamykanie z właściwości Managera, na wypadek sygnału pominiętego w restarcie.

        Błąd odczytu zostawia dotychczasową wartość.
        """
        for key, prop in MANAGER_FLAGS.items():
            before = self._signals[key]
            try:
                value = await logind.manager_flag(bus, prop, timeout_s=self._timeout_s)
            except DBusCallError as exc:
                log.warning("logind_manager_flag_failed", property=prop, error=str(exc))
                continue
            if self._signals[key] == before:
                self._apply(**{key: value})

    async def _poll(self, source: str, read: Coroutine[Any, Any, bool]) -> bool:
        """Odczyt wejścia blokady źródła; zwraca, czy się udał.

        Odczyt, w trakcie którego przyszedł sygnał tego wejścia, jest odrzucany (sygnał jest
        nowszy). Błąd i brak odpowiedzi w limicie czasu to utrata źródła. Po przekroczeniu
        limitu czekamy na spóźnioną odpowiedź i ją odrzucamy: w locie jest najwyżej jedno
        wywołanie, więc zawieszona usługa nie gromadzi oczekujących odpowiedzi.
        """
        key = LOCK_INPUT[source]
        before = self._signals[key]
        task = asyncio.ensure_future(read)
        try:
            done, _ = await asyncio.wait({task}, timeout=self._timeout_s)
            if not done:
                self._lose(source, f"Timeout: brak odpowiedzi w {self._timeout_s} s")
                await asyncio.wait({task})
                if not task.cancelled():
                    task.exception()  # odpowiedź nieaktualna; pobrany wyjątek nie trafi do logu
                return False
            value = task.result()
        except DBusCallError as exc:
            self._lose(source, str(exc))
            return False
        finally:
            task.cancel()
        self._report(source, None)
        if self._signals[key] == before:
            self._apply(**{key: value})
        return True

    def _trusted(self, msg: Message, service: str) -> bool:
        """Czy to sygnał od bieżącego właściciela `service`; przy okazji śledzi właściciela.

        Reguły dopasowania nie filtrują sygnałów wysłanych wprost do nas (unicast), a polityka
        szyny systemowej pozwala na nie każdemu, więc nadawcę sprawdzamy sami.
        """
        if msg.message_type != MessageType.SIGNAL:
            return False
        is_change, owner = owner_change(msg, service)
        if is_change:
            self._signals[service] += 1
            self._owners[service] = owner
            return False
        trusted = self._owners.get(service)
        return trusted is not None and msg.sender == trusted

    def _on_system_message(self, msg: Message) -> None:
        if not self._trusted(msg, logind.LOGIND):
            return
        if msg.interface == PROPERTIES_IFACE and msg.member == "PropertiesChanged":
            if msg.path != self._session_path or msg.signature != "sa{sv}as":
                return
            interface, changed, _invalidated = msg.body
            if interface == logind.SESSION_IFACE and "LockedHint" in changed:
                self._signal("logind_locked", bool(changed["LockedHint"].value))
        elif msg.path == logind.MANAGER_PATH and msg.interface == logind.MANAGER_IFACE:
            if msg.member == "PrepareForSleep" and msg.signature == "b":
                self._signal("sleeping", bool(msg.body[0]))
            elif msg.member == "PrepareForShutdown" and msg.signature == "b":
                self._signal("shutting_down", bool(msg.body[0]))
            elif msg.member == "SessionRemoved" and msg.signature == "so":
                if self._session_path is not None and msg.body[1] == self._session_path:
                    self._apply(logged_out=True)

    def _on_session_message(self, msg: Message) -> None:
        if not self._trusted(msg, gnome_screensaver.NAME):
            return
        if (
            msg.path == gnome_screensaver.PATH
            and msg.interface == gnome_screensaver.IFACE
            and msg.member == "ActiveChanged"
            and msg.signature == "b"
        ):
            self._signal("gnome_active", bool(msg.body[0]))

    def _signal(self, key: str, value: bool) -> None:
        self._signals[key] += 1
        self._apply(**{key: value})

    def _lose(self, source: str, error: str) -> None:
        """Źródło przestało odpowiadać: wykrywanie niedostępne, zgłoszona blokada zostaje."""
        self._report(source, error)
        key = LOCK_INPUT[source]
        self._apply(**{key: after_loss(getattr(self._tracker.inputs, key))})

    def _report(self, source: str, error: str | None) -> None:
        """Stan wykrywania dla `health`; zmiana trafia do logu raz, a nie przy każdym odpytaniu."""
        self._detection[source] = OK if error is None else UNAVAILABLE
        if source in self._errors and self._errors[source] == error:
            return
        self._errors[source] = error
        if error is None:
            log.info("session_detection_ok", source=source)
        else:
            log.warning("session_detection_failed", source=source, error=error)

    def _apply(self, **changes: bool | None) -> bool:
        """Zmienia wejścia automatu; zwraca, czy zmienił się stan (wtedy publikuje i emituje)."""
        if self._ctx is None:
            # Przed pierwszym `run()` (zatrzymanie tuż po starcie) tylko zapamiętuje zmianę.
            # `run()` zaczyna od publikacji stanu automatu, więc wylogowanie nie ginie.
            self._tracker.update(**changes)
            return False
        was_sleeping = self._tracker.inputs.sleeping
        transition = self._tracker.update(**changes)
        resumed = was_sleeping and not self._tracker.inputs.sleeping
        if transition is not None:
            self._ctx.publish(self._tracker.data())
            self._ctx.emit("session.changed", {"state": str(transition.current)})
            log.info(
                "session_changed",
                previous=str(transition.previous),
                state=str(transition.current),
            )
        unlocked = (
            transition is not None
            and transition.current == SessionStateName.ACTIVE
            and transition.previous in LOCKISH
        )
        if resumed or unlocked:
            self._ctx.request_refresh_all()
        return transition is not None
