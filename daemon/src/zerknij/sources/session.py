"""`session` topic (spec §7.1): lock, sleep, logout.

Sources: `LockedHint` from logind (primary, system bus), `org.gnome.ScreenSaver.ActiveChanged`
(fallback, session bus) and polling both every 2 s as a safety net.

Fail-closed (spec §6), i.e. no failure or race yields `active`:
- each source has its own loop, so a hang in one does not stall the other;
- a read during which a signal for the same input arrived is discarded;
- losing a source (error, timeout, broken bus, restart) does not clear a reported lock;
- signals are accepted only from the current owner of the service name and from the proper path.
"""

import asyncio
import os
from collections import Counter
from collections.abc import Callable, Coroutine
from typing import Any

import structlog
from dbus_fast import BusType, Message, MessageType
from dbus_fast.aio import MessageBus

from zerknij.core.clock import Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.core.topics import ErrorKind
from zerknij.integrations import gnome_screensaver, logind
from zerknij.integrations.dbus_util import (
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
from zerknij.sources.session_logic import SessionStateName, SessionTracker

log = structlog.get_logger(__name__)

POLL_S = 2.0
RESOLVE_RETRY_S = 5.0
LOCKISH = frozenset({SessionStateName.LOCKED, SessionStateName.SUSPENDING})
OK = "ok"
UNAVAILABLE = "unavailable"
# Detection source (key `detection_status`) and the automaton input it feeds.
LOCK_INPUT = {"logind": "logind_locked", "gnome": "gnome_active"}
MANAGER_FLAGS = {"sleeping": "PreparingForSleep", "shutting_down": "PreparingForShutdown"}


LOCK_PREFIX = "Blokada ekranu"


class SessionLockError(Exception):
    """A failed screen lock; the message is built only from constants (DBus error name, not its
    text).
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def after_loss(value: bool | None) -> bool | None:
    """Lock input after losing a source (error, timeout, broken bus, restart).

    A reported lock stays: only an explicit `false` from the same source can clear it.
    A missing lock becomes unknown (`None`, source skipped), which never yields `active`.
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
        # Trusted sender of service signals: the unique connection name that owns its name.
        self._owners: dict[str, str | None] = {}
        # Signal counters per automaton input and per service name: a read during which a signal
        # arrived is discarded (otherwise a stale read could "unlock" the session).
        self._signals: Counter[str] = Counter()
        self._detection = {"logind": UNAVAILABLE, "gnome": UNAVAILABLE}
        self._errors: dict[str, str | None] = {}

    def detection_status(self) -> dict[str, str]:
        return dict(self._detection)

    def mark_logging_out(self) -> None:
        self._apply(logged_out=True)

    async def lock(self) -> None:
        """Locks the graphical session through logind (`Session.Lock`) on a separate connection.

        The `locked` state then arrives the usual way (`LockedHint`, `ActiveChanged`).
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
            ctx.publish(self._tracker.data())  # after a failure the topic is `stale`
        system: MessageBus | None = None
        session: MessageBus | None = None
        tasks: list[asyncio.Task[None]] = []
        try:
            system = await self._try_connect(self._system_address, BusType.SYSTEM, "logind")
            session = await self._try_connect(self._session_address, BusType.SESSION, "gnome")
            if system is None and session is None:
                raise SourceFailure(ErrorKind.UNAVAILABLE, "Brak połączenia z szyną DBus")
            # Separate loops: a hang in one service does not stall the other or the detection of a
            # broken bus.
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
        """Broken bus: immediate loss of the source and restart, without waiting for polling."""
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
        """Listening for service signals and its current owner (the trusted sender)."""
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
                path = None  # after a read error the session is looked up again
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
        """Sleep and shutdown from Manager properties, in case of a signal missed during a restart.

        A read error leaves the existing value.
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
        """Reads the source's lock input; returns whether it succeeded.

        A read during which a signal for this input arrived is discarded (the signal is newer). An
        error and no reply within the timeout are a source loss. After the timeout we wait for the
        late reply and discard it: at most one call is in flight, so a hung service does not
        accumulate pending replies.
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
                    task.exception()  # stale reply; the retrieved exception does not reach the log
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
        """Whether this is a signal from the current owner of `service`; also tracks the owner.

        Match rules do not filter signals sent directly to us (unicast), and the system bus policy
        allows them from anyone, so we check the sender ourselves.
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
        """The source stopped responding: detection unavailable, the reported lock stays."""
        self._report(source, error)
        key = LOCK_INPUT[source]
        self._apply(**{key: after_loss(getattr(self._tracker.inputs, key))})

    def _report(self, source: str, error: str | None) -> None:
        """Detection state for `health`; a change is logged once, not on every poll."""
        self._detection[source] = OK if error is None else UNAVAILABLE
        if source in self._errors and self._errors[source] == error:
            return
        self._errors[source] = error
        if error is None:
            log.info("session_detection_ok", source=source)
        else:
            log.warning("session_detection_failed", source=source, error=error)

    def _apply(self, **changes: bool | None) -> bool:
        """Changes the automaton inputs; returns whether the state changed (then it publishes and
        emits).
        """
        if self._ctx is None:
            # Before the first `run()` (a stop right after startup) it only remembers the change.
            # `run()` starts by publishing the automaton state, so a logout is not lost.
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
