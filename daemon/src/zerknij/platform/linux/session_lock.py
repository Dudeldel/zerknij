"""Session lock on Linux (spec §7.1): logind and GNOME ScreenSaver.

Backends: `LockedHint` from logind (primary, system bus), `org.gnome.ScreenSaver.ActiveChanged`
(fallback, session bus) and polling both every 2 s as a safety net.

Fail-closed (spec §6), i.e. no failure or race yields `active`:
- each backend has its own loop, so a hang in one does not stall the other;
- a read during which a signal for the same input arrived is discarded;
- losing a backend (error, timeout, broken bus, restart) does not clear a reported lock;
- signals are accepted only from the current owner of the service name and from the proper path.
"""

import sys

assert sys.platform == "linux"

import asyncio
import os
from collections import Counter
from collections.abc import Callable, Coroutine
from typing import Any

import structlog
from dbus_fast import BusType, Message, MessageType
from dbus_fast.aio import MessageBus

from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.platform.linux.dbus import (
    CALL_TIMEOUT_S,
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
from zerknij.platform.session_lock import SessionLockError, SessionLockSink
from zerknij.sources.session_logic import after_loss

log = structlog.get_logger(__name__)

POLL_S = 2.0
RESOLVE_RETRY_S = 5.0
LOCK_PREFIX = "Blokada ekranu"
# Detection backend (key of `detection_status`) and the automaton input it feeds.
LOCK_INPUT = {"logind": "session_locked", "gnome": "screensaver_active"}
MANAGER_FLAGS = {"sleeping": "PreparingForSleep", "shutting_down": "PreparingForShutdown"}

# systemd-logind: finding the graphical session and reading LockedHint.
LOGIND = "org.freedesktop.login1"
MANAGER_PATH = "/org/freedesktop/login1"
SESSION_PATH_PREFIX = "/org/freedesktop/login1/session"
MANAGER_IFACE = "org.freedesktop.login1.Manager"
USER_IFACE = "org.freedesktop.login1.User"
SESSION_IFACE = "org.freedesktop.login1.Session"
GRAPHICAL_TYPES = frozenset({"wayland", "x11"})
MANAGER_RULE = f"type='signal',sender='{LOGIND}',path='{MANAGER_PATH}',interface='{MANAGER_IFACE}'"
# One rule for all sessions (the receiver checks the path of ours), so looking the session up
# again does not add rules.
SESSION_PROPERTIES_RULE = (
    f"type='signal',sender='{LOGIND}',interface='{PROPERTIES_IFACE}',member='PropertiesChanged',"
    f"path_namespace='{SESSION_PATH_PREFIX}',arg0='{SESSION_IFACE}'"
)

# GNOME ScreenSaver on the session bus (fallback backend).
GNOME = "org.gnome.ScreenSaver"
GNOME_PATH = "/org/gnome/ScreenSaver"
GNOME_IFACE = "org.gnome.ScreenSaver"
ACTIVE_CHANGED_RULE = (
    f"type='signal',sender='{GNOME}',path='{GNOME_PATH}',interface='{GNOME_IFACE}',"
    "member='ActiveChanged'"
)


async def _resolve_graphical_session(
    bus: MessageBus, uid: int, *, timeout_s: float | None = CALL_TIMEOUT_S
) -> str | None:
    """Object path of the user's graphical session, or None.

    A process outside the session (a systemd --user service) cannot use `session/auto`, so we take
    `User.Display`, and when it is empty, the first active graphical session from `ListSessions`.
    """
    user_path = (
        await call(
            bus,
            destination=LOGIND,
            path=MANAGER_PATH,
            interface=MANAGER_IFACE,
            member="GetUser",
            signature="u",
            body=[uid],
            timeout_s=timeout_s,
        )
    )[0]
    display = await get_property(bus, LOGIND, user_path, USER_IFACE, "Display", timeout_s=timeout_s)
    if display and display[1] not in ("", "/"):
        return str(display[1])
    sessions = (
        await call(
            bus,
            destination=LOGIND,
            path=MANAGER_PATH,
            interface=MANAGER_IFACE,
            member="ListSessions",
            timeout_s=timeout_s,
        )
    )[0]
    for _sid, session_uid, _user, _seat, session_path in sessions:
        if session_uid != uid:
            continue
        kind = await get_property(
            bus, LOGIND, session_path, SESSION_IFACE, "Type", timeout_s=timeout_s
        )
        session_class = await get_property(
            bus, LOGIND, session_path, SESSION_IFACE, "Class", timeout_s=timeout_s
        )
        active = await get_property(
            bus, LOGIND, session_path, SESSION_IFACE, "Active", timeout_s=timeout_s
        )
        if kind in GRAPHICAL_TYPES and session_class == "user" and active:
            return str(session_path)
    return None


async def _locked_hint(
    bus: MessageBus, session_path: str, *, timeout_s: float | None = CALL_TIMEOUT_S
) -> bool:
    return bool(
        await get_property(
            bus, LOGIND, session_path, SESSION_IFACE, "LockedHint", timeout_s=timeout_s
        )
    )


async def _manager_flag(
    bus: MessageBus, name: str, *, timeout_s: float | None = CALL_TIMEOUT_S
) -> bool:
    """`PreparingForSleep` or `PreparingForShutdown`: counterparts of the `PrepareFor*` signals."""
    return bool(
        await get_property(bus, LOGIND, MANAGER_PATH, MANAGER_IFACE, name, timeout_s=timeout_s)
    )


async def _lock_session(
    bus: MessageBus, session_path: str, *, timeout_s: float | None = CALL_TIMEOUT_S
) -> None:
    """`Session.Lock`: logind asks the desktop to lock this session's screen (own session, no
    polkit).
    """
    await call(
        bus,
        destination=LOGIND,
        path=session_path,
        interface=SESSION_IFACE,
        member="Lock",
        timeout_s=timeout_s,
    )


async def _gnome_active(bus: MessageBus, *, timeout_s: float | None = CALL_TIMEOUT_S) -> bool:
    body = await call(
        bus,
        destination=GNOME,
        path=GNOME_PATH,
        interface=GNOME_IFACE,
        member="GetActive",
        timeout_s=timeout_s,
    )
    return bool(body[0])


class LinuxSessionLock:
    """`SessionLock` through logind and GNOME ScreenSaver on DBus."""

    def __init__(
        self,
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
        self._sink: SessionLockSink | None = None
        self._session_path: str | None = None
        # Trusted sender of service signals: the unique connection name that owns its name.
        self._owners: dict[str, str | None] = {}
        # Signal counters per automaton input and per service name: a read during which a signal
        # arrived is discarded (otherwise a stale read could "unlock" the session).
        self._signals: Counter[str] = Counter()
        self._errors: dict[str, str | None] = {}
        # Lock inputs as last passed to the sink: a lost backend keeps the lock it reported.
        self._reported: dict[str, bool | None] = dict.fromkeys(LOCK_INPUT.values())

    async def lock(self) -> None:
        """Locks the graphical session through logind (`Session.Lock`) on a separate connection.

        The `locked` state then arrives the usual way (`LockedHint`, `ActiveChanged`).
        """
        try:
            bus = await connect(self._system_address, BusType.SYSTEM)
        except (OSError, ValueError) as exc:
            raise SessionLockError(f"{LOCK_PREFIX}: logind ({type(exc).__name__})") from exc
        try:
            path = await _resolve_graphical_session(bus, self._uid, timeout_s=self._timeout_s)
            if path is None:
                raise SessionLockError(f"{LOCK_PREFIX}: brak sesji graficznej")
            await _lock_session(bus, path, timeout_s=self._timeout_s)
        except DBusCallError as exc:
            raise SessionLockError(f"{LOCK_PREFIX}: logind ({exc.name})") from exc
        finally:
            bus.disconnect()
        log.info("session_lock_requested")

    async def diagnose(self) -> list[Check]:
        return [await self._diagnose_logind(), await self._diagnose_gnome()]

    async def _diagnose_logind(self) -> Check:
        try:
            bus = await asyncio.wait_for(
                connect(self._system_address, BusType.SYSTEM), self._timeout_s
            )
        except TimeoutError:
            return Check(
                "check_name.lock_logind",
                False,
                "check.system_bus_timeout",
                {"seconds": f"{self._timeout_s:g}"},
            )
        except Exception as exc:
            return Check(
                "check_name.lock_logind", False, "check.system_bus_missing", {"error": str(exc)}
            )
        try:
            path = await _resolve_graphical_session(bus, self._uid, timeout_s=self._timeout_s)
            if path is None:
                return Check("check_name.lock_logind", False, "check.logind_no_session")
            locked = await _locked_hint(bus, path, timeout_s=self._timeout_s)
            return Check(
                "check_name.lock_logind",
                True,
                "check.logind_session",
                {"path": str(path), "locked": str(locked)},
            )
        except DBusCallError as exc:
            return Check("check_name.lock_logind", False, "check.message", {"message": str(exc)})
        finally:
            bus.disconnect()

    async def _diagnose_gnome(self) -> Check:
        try:
            bus = await asyncio.wait_for(
                connect(self._session_address, BusType.SESSION), self._timeout_s
            )
        except TimeoutError:
            return Check(
                "check_name.lock_gnome",
                False,
                "check.session_bus_timeout",
                {"seconds": f"{self._timeout_s:g}"},
            )
        except Exception as exc:
            return Check(
                "check_name.lock_gnome", False, "check.session_bus_missing", {"error": str(exc)}
            )
        try:
            active = await _gnome_active(bus, timeout_s=self._timeout_s)
            return Check(
                "check_name.lock_gnome", True, "check.gnome_active", {"active": str(active)}
            )
        except DBusCallError as exc:
            return Check("check_name.lock_gnome", False, "check.message", {"message": str(exc)})
        finally:
            bus.disconnect()

    async def run(self, sink: SessionLockSink) -> None:
        self._sink = sink
        self._session_path = None
        self._owners = {LOGIND: None, GNOME: None}
        self._errors = {}
        for backend in LOCK_INPUT:
            sink.report_detection(backend, False)
        # A restart is a loss of every backend.
        self._set(**{key: after_loss(value) for key, value in self._reported.items()})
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
        """Broken bus: immediate loss of the backend and restart, without waiting for polling."""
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
            bus, LOGIND, self._on_system_message, (MANAGER_RULE, SESSION_PROPERTIES_RULE)
        )
        await self._read_manager_flags(bus)
        path: str | None = None
        while True:
            if path is None:
                path = await self._resolve(bus)
                if path is None:
                    await asyncio.sleep(self._resolve_retry_s)
                    continue
            if not await self._poll("logind", _locked_hint(bus, path, timeout_s=None)):
                path = None  # after a read error the session is looked up again
            await asyncio.sleep(self._poll_s)

    async def _watch_gnome(self, bus: MessageBus) -> None:
        await self._subscribe(bus, GNOME, self._on_session_message, (ACTIVE_CHANGED_RULE,))
        while True:
            await self._poll("gnome", _gnome_active(bus, timeout_s=None))
            await asyncio.sleep(self._poll_s)

    async def _resolve(self, bus: MessageBus) -> str | None:
        try:
            path = await _resolve_graphical_session(bus, self._uid, timeout_s=self._timeout_s)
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
                value = await _manager_flag(bus, prop, timeout_s=self._timeout_s)
            except DBusCallError as exc:
                log.warning("logind_manager_flag_failed", property=prop, error=str(exc))
                continue
            if self._signals[key] == before:
                self._set(**{key: value})

    async def _poll(self, source: str, read: Coroutine[Any, Any, bool]) -> bool:
        """Reads the backend's lock input; returns whether it succeeded.

        A read during which a signal for this input arrived is discarded (the signal is newer). An
        error and no reply within the timeout are a backend loss. After the timeout we wait for the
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
            self._set(**{key: value})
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
        if not self._trusted(msg, LOGIND):
            return
        if msg.interface == PROPERTIES_IFACE and msg.member == "PropertiesChanged":
            if msg.path != self._session_path or msg.signature != "sa{sv}as":
                return
            interface, changed, _invalidated = msg.body
            if interface == SESSION_IFACE and "LockedHint" in changed:
                self._signal("session_locked", bool(changed["LockedHint"].value))
        elif msg.path == MANAGER_PATH and msg.interface == MANAGER_IFACE:
            if msg.member == "PrepareForSleep" and msg.signature == "b":
                self._signal("sleeping", bool(msg.body[0]))
            elif msg.member == "PrepareForShutdown" and msg.signature == "b":
                self._signal("shutting_down", bool(msg.body[0]))
            elif msg.member == "SessionRemoved" and msg.signature == "so":
                if self._session_path is not None and msg.body[1] == self._session_path:
                    self._set(logged_out=True)

    def _on_session_message(self, msg: Message) -> None:
        if not self._trusted(msg, GNOME):
            return
        if (
            msg.path == GNOME_PATH
            and msg.interface == GNOME_IFACE
            and msg.member == "ActiveChanged"
            and msg.signature == "b"
        ):
            self._signal("screensaver_active", bool(msg.body[0]))

    def _signal(self, key: str, value: bool) -> None:
        self._signals[key] += 1
        self._set(**{key: value})

    def _lose(self, source: str, error: str) -> None:
        """The backend stopped responding: detection unavailable, the reported lock stays."""
        self._report(source, error)
        key = LOCK_INPUT[source]
        self._set(**{key: after_loss(self._reported[key])})

    def _report(self, source: str, error: str | None) -> None:
        """Detection state for `health`; a change is logged once, not on every poll."""
        assert self._sink is not None  # set by `run()` before any backend starts
        self._sink.report_detection(source, error is None)
        if source in self._errors and self._errors[source] == error:
            return
        self._errors[source] = error
        if error is None:
            log.info("session_detection_ok", source=source)
        else:
            log.warning("session_detection_failed", source=source, error=error)

    def _set(self, **changes: bool | None) -> None:
        assert self._sink is not None  # set by `run()` before any backend starts
        for key, value in changes.items():
            if key in self._reported:
                self._reported[key] = value
        self._sink.set_inputs(**changes)
