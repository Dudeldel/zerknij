"""Źródło `session` na prywatnej szynie z atrapami logind i GNOME (spec §15, Załącznik A)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol

import pytest
from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus

from deskstation.core import supervisor as supervisor_module
from deskstation.core.clock import SystemClock
from deskstation.core.db import Database
from deskstation.core.events import EventBus, EventSubscription
from deskstation.core.privacy import is_active
from deskstation.core.store import StateStore
from deskstation.core.supervisor import Supervisor
from deskstation.core.topics import TopicStatus
from deskstation.integrations.dbus_util import (
    CALL_TIMEOUT_S,
    DBUS_NAME,
    DBUS_PATH,
    call,
    wait_disconnected,
)
from deskstation.sources.session import RESOLVE_RETRY_S, SessionSource
from tests.helpers.fake_dbus import (
    SESSION_PATH,
    UID,
    FakeDesktop,
    PrivateBus,
    ReplyGate,
    export_desktop,
    start_private_bus,
)
from tests.helpers.sources import ScriptedSource, Value
from tests.helpers.wait import wait_until

PROPERTIES = "org.freedesktop.DBus.Properties"
SESSION_IFACE = "org.freedesktop.login1.Session"
MANAGER_IFACE = "org.freedesktop.login1.Manager"
GNOME = "org.gnome.ScreenSaver"
GNOME_PATH = "/org/gnome/ScreenSaver"


@dataclass
class Running:
    store: StateStore
    events: EventSubscription
    source: SessionSource
    probe: ScriptedSource
    supervisor: Supervisor

    def state(self) -> str | None:
        topic = self.store.get("session")
        return None if topic is None or topic.data is None else str(topic.data["state"])

    def active(self) -> bool:
        return is_active(self.store.get("session"))

    def status(self) -> TopicStatus | None:
        topic = self.store.get("session")
        return None if topic is None else topic.status

    async def emitted_states(self) -> list[str]:
        states: list[str] = []
        while True:
            try:
                event = await asyncio.wait_for(self.events.next(), 0.05)
            except TimeoutError:
                return states
            states.append(event.data["state"])


class StartSession(Protocol):
    async def __call__(
        self,
        poll_s: float,
        *,
        system: str | None = None,
        session: str | None = None,
        resolve_retry_s: float = RESOLVE_RETRY_S,
        call_timeout_s: float = CALL_TIMEOUT_S,
    ) -> Running: ...


@pytest.fixture
async def run_session(private_bus: str) -> AsyncIterator[StartSession]:
    started: list[Running] = []

    async def start(
        poll_s: float,
        *,
        system: str | None = None,
        session: str | None = None,
        resolve_retry_s: float = RESOLVE_RETRY_S,
        call_timeout_s: float = CALL_TIMEOUT_S,
    ) -> Running:
        clock = SystemClock()
        store = StateStore(Database(None), clock)
        events = EventBus(clock)
        supervisor = Supervisor(store, events, clock)
        source = SessionSource(
            clock,
            uid=UID,
            system_bus_address=system or private_bus,
            session_bus_address=session or private_bus,
            poll_s=poll_s,
            resolve_retry_s=resolve_retry_s,
            call_timeout_s=call_timeout_s,
        )
        probe = ScriptedSource("probe", [Value(n=1)], interval=3600)
        supervisor.add(source)
        supervisor.add(probe)
        running = Running(store, events.subscribe(), source, probe, supervisor)
        supervisor.start()
        started.append(running)
        return running

    yield start
    for running in started:
        await running.supervisor.stop()


@pytest.fixture
async def other_bus() -> AsyncIterator[PrivateBus]:
    """Druga szyna, którą test może zatrzymać (np. szyna sesji z GNOME)."""
    async with start_private_bus() as bus:
        yield bus


@pytest.fixture
def fast_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    """Restart źródła po awarii bez sekundowego backoffu Supervisora."""
    monkeypatch.setattr(supervisor_module, "EVENT_RESTART_MIN_S", 0.05)


async def hold_next_read(gate: ReplyGate) -> None:
    """Wstrzymuje następny odczyt i czeka, aż źródło go wyśle (odczyt „w locie”)."""
    gate.hold()
    await asyncio.wait_for(gate.arrived.wait(), 2.0)


async def other_connections(bus: MessageBus, *known: str) -> list[str]:
    """Unikalne nazwy pozostałych połączeń z szyną, czyli połączeń źródła `session`."""
    reply = await bus.call(
        Message(
            destination="org.freedesktop.DBus",
            path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus",
            member="ListNames",
        )
    )
    assert reply is not None
    skip = {bus.unique_name, *known}
    return [name for name in reply.body[0] if name.startswith(":") and name not in skip]


def signal(path: str, interface: str, member: str, signature: str, body: list[object]) -> Message:
    return Message.new_signal(path, interface, member, signature, body)


def locked_hint_changed(path: str, interface: str, locked: bool) -> Message:
    return signal(
        path,
        PROPERTIES,
        "PropertiesChanged",
        "sa{sv}as",
        [interface, {"LockedHint": Variant("b", locked)}, []],
    )


async def lock_both(desktop: FakeDesktop, running: Running) -> None:
    assert desktop.session is not None and desktop.screensaver is not None
    await wait_until(lambda: running.state() == "active")
    desktop.session.set_locked(True)
    desktop.screensaver.set_active(True)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)


async def wait_logind_ready(running: Running) -> None:
    """Czeka, aż źródło logind jest gotowe na sygnały, których stan nie wynika z odczytu.

    Pierwszy udany odczyt `LockedHint` (`logind: ok`) następuje po zainstalowaniu reguł
    dopasowania i po rozpoznaniu sesji. Sam stan `active` może pochodzić z samego GNOME;
    `SessionRemoved` wysłany wcześniej przepadłby (jest tylko sygnałem, bez odczytu zastępczego).
    """
    await wait_until(lambda: running.source.detection_status()["logind"] == "ok")


async def test_private_bus_starts_no_real_services(private_bus: str) -> None:
    """Szyna testowa nie zna usług systemu: wywołanie nazwy bez właściciela (np. GetActive bez
    atrapy GNOME) nie może uruchomić prawdziwego `gjs …/org.gnome.ScreenSaver`."""
    bus = await MessageBus(bus_address=private_bus).connect()
    try:
        body = await call(
            bus,
            destination=DBUS_NAME,
            path=DBUS_PATH,
            interface=DBUS_NAME,
            member="ListActivatableNames",
        )
    finally:
        bus.disconnect()
        await asyncio.wait_for(wait_disconnected(bus), 1.0)
    assert body[0] == [DBUS_NAME]


async def test_signals_follow_appendix_a(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None and desktop.screensaver is not None
    running = await run_session(30.0)  # długi interwał: działa ścieżka sygnałów
    await wait_until(lambda: running.state() == "active")
    desktop.session.set_locked(True)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    desktop.screensaver.set_active(True)
    desktop.screensaver.set_active(False)
    await asyncio.sleep(0.1)
    assert running.state() == "locked"
    desktop.session.set_locked(False)
    await wait_until(lambda: running.state() == "active", timeout=1.0)
    assert await running.emitted_states() == ["active", "locked", "active"]
    await wait_until(lambda: running.probe.calls == 2)  # odblokowanie odświeża źródła


async def test_poll_catches_missed_signal(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    running = await run_session(0.1)
    await wait_until(lambda: running.state() == "active")
    desktop.session.set_locked(True, emit=False)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)


async def test_logind_alone_is_enough(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus, with_gnome=False)
    assert desktop.session is not None
    running = await run_session(0.1)
    await wait_until(lambda: running.state() == "active")
    assert running.source.detection_status() == {"logind": "ok", "gnome": "unavailable"}
    desktop.session.set_locked(True)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)


async def test_gnome_alone_is_enough(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus, with_logind=False)
    assert desktop.screensaver is not None
    running = await run_session(30.0, resolve_retry_s=0.05)
    await wait_until(lambda: running.state() == "active")
    assert running.source.detection_status() == {"logind": "unavailable", "gnome": "ok"}
    desktop.screensaver.set_active(True)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    desktop.screensaver.set_active(False)
    await wait_until(lambda: running.state() == "active", timeout=1.0)


async def test_no_services_means_unknown(private_bus: str, run_session: StartSession) -> None:
    running = await run_session(0.05)
    await asyncio.sleep(0.3)
    assert running.state() == "unknown"
    assert running.source.detection_status() == {"logind": "unavailable", "gnome": "unavailable"}


async def test_falls_back_to_list_sessions(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(
        private_bus, display=("", "/"), sessions=[("2", UID, "pc30", "seat0", SESSION_PATH)]
    )
    assert desktop.session is not None
    running = await run_session(30.0)
    await wait_until(lambda: running.source.detection_status()["logind"] == "ok")
    desktop.session.set_locked(True)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)


async def test_resolve_retry_does_not_wait_for_poll(
    private_bus: str, run_session: StartSession
) -> None:
    assert RESOLVE_RETRY_S == 5.0  # spec §7.1: ponowna próba co 5 s
    desktop = await export_desktop(private_bus, with_gnome=False, display=("", "/"))
    assert desktop.manager is not None and desktop.user is not None
    manager, user = desktop.manager, desktop.user
    running = await run_session(30.0, resolve_retry_s=0.05)
    await wait_until(lambda: manager.get_user_calls >= 3, timeout=1.0)
    assert running.state() == "unknown"
    user.set_display(("2", SESSION_PATH))  # sesja graficzna pojawia się później
    await wait_until(lambda: running.state() == "active", timeout=1.0)


async def test_suspend_and_resume(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.manager is not None
    running = await run_session(30.0)
    await wait_until(lambda: running.state() == "active" and running.probe.calls == 1)
    desktop.manager.PrepareForSleep(True)
    await wait_until(lambda: running.state() == "suspending", timeout=1.0)
    desktop.manager.PrepareForSleep(False)
    await wait_until(lambda: running.state() == "active", timeout=1.0)
    await wait_until(lambda: running.probe.calls == 2)


async def test_shutdown_and_cancelled_shutdown(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.manager is not None
    running = await run_session(30.0)
    await wait_until(lambda: running.state() == "active")
    desktop.manager.PrepareForShutdown(True)
    await wait_until(lambda: running.state() == "logging_out", timeout=1.0)
    desktop.manager.PrepareForShutdown(False)  # zamknięcie anulowane (np. inhibitor)
    await wait_until(lambda: running.state() == "active", timeout=1.0)
    assert await running.emitted_states() == ["active", "logging_out", "active"]


async def test_session_removed_means_logging_out(
    private_bus: str, run_session: StartSession
) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.manager is not None
    running = await run_session(30.0)
    await wait_until(lambda: running.state() == "active")
    await wait_logind_ready(running)
    desktop.manager.SessionRemoved("2", SESSION_PATH)
    await wait_until(lambda: running.state() == "logging_out", timeout=1.0)


async def test_logout_is_terminal_after_cancelled_shutdown(
    private_bus: str, run_session: StartSession
) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.manager is not None
    running = await run_session(30.0)
    await wait_until(lambda: running.state() == "active")
    await wait_logind_ready(running)
    desktop.manager.SessionRemoved("2", SESSION_PATH)
    await wait_until(lambda: running.state() == "logging_out", timeout=1.0)
    desktop.manager.PrepareForShutdown(False)  # anulowane zamknięcie nie cofa wylogowania
    await asyncio.sleep(0.3)
    assert running.state() == "logging_out"


async def test_mark_logging_out(private_bus: str, run_session: StartSession) -> None:
    await export_desktop(private_bus)
    running = await run_session(30.0)
    await wait_until(lambda: running.state() == "active")
    running.source.mark_logging_out()
    assert running.state() == "logging_out"


async def test_mark_logging_out_before_first_run(
    private_bus: str, run_session: StartSession
) -> None:
    """Zatrzymanie tuż po starcie: zadanie `session` jeszcze nie ruszyło, a wylogowanie zostaje."""
    await export_desktop(private_bus)
    running = await run_session(0.05)
    running.source.mark_logging_out()  # przed pierwszym krokiem zadania źródła
    ok = {"logind": "ok", "gnome": "ok"}
    await wait_until(lambda: running.source.detection_status() == ok)
    assert running.state() == "logging_out"
    assert "active" not in await running.emitted_states()


async def test_stale_logind_read_cannot_unlock(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus, with_gnome=False)
    assert desktop.session is not None
    running = await run_session(0.05, call_timeout_s=5.0)
    await wait_until(lambda: running.state() == "active")
    gate = desktop.locked_hint_gate
    await hold_next_read(gate)  # odczyt w locie niesie LockedHint=false
    desktop.session.set_locked(True)  # Super+L w trakcie odczytu
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    gate.release()  # spóźnione „false” dociera do źródła
    await hold_next_read(gate)  # następny odczyt wyszedł, więc poprzedni został obsłużony
    assert running.state() == "locked"
    assert await running.emitted_states() == ["active", "locked"]


async def test_stale_gnome_read_cannot_unlock(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus, with_logind=False)
    assert desktop.screensaver is not None
    running = await run_session(0.05, resolve_retry_s=0.05, call_timeout_s=5.0)
    await wait_until(lambda: running.state() == "active")
    gate = desktop.get_active_gate
    await hold_next_read(gate)
    desktop.screensaver.set_active(True)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    gate.release()
    await hold_next_read(gate)
    assert running.state() == "locked"
    assert await running.emitted_states() == ["active", "locked"]


async def test_slow_gnome_read_cannot_undo_logind_lock(
    private_bus: str, run_session: StartSession
) -> None:
    """Scenariusz z przeglądu: LockedHint przychodzi, gdy GetActive jeszcze nie wrócił."""
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    running = await run_session(0.05, call_timeout_s=5.0)
    await wait_until(lambda: running.state() == "active")
    gate = desktop.get_active_gate
    await hold_next_read(gate)
    desktop.session.set_locked(True)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    gate.release()  # GNOME odpowiada „false” (sygnał GNOME przyszedłby ~0,8 s później)
    await hold_next_read(gate)
    assert running.state() == "locked"
    assert await running.emitted_states() == ["active", "locked"]


async def test_hung_gnome_does_not_stop_logind(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    running = await run_session(0.05, call_timeout_s=0.1)
    await wait_until(lambda: running.state() == "active")
    gate = desktop.get_active_gate
    await hold_next_read(gate)  # GetActive już nie wróci
    desktop.session.set_locked(True, emit=False)  # widoczne tylko w odpytywaniu logind
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    await wait_until(lambda: running.source.detection_status()["gnome"] == "unavailable")
    await asyncio.sleep(0.3)  # kilka okresów odpytywania
    assert gate.calls == 1  # zawieszona usługa nie dostaje kolejnych wywołań
    assert running.source.detection_status()["logind"] == "ok"


@pytest.mark.parametrize("source", ["logind", "gnome"])
async def test_timeout_keeps_reported_lock(
    private_bus: str, run_session: StartSession, source: str
) -> None:
    """Blokadę zgłasza jedno źródło, drugie mówi „false”; zawieszenie zgłaszającego nie odblokowuje."""
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None and desktop.screensaver is not None
    running = await run_session(0.05, call_timeout_s=0.1)
    await wait_until(lambda: running.state() == "active")
    if source == "logind":
        desktop.session.set_locked(True)
        gate = desktop.locked_hint_gate
    else:
        desktop.screensaver.set_active(True)
        gate = desktop.get_active_gate
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    await hold_next_read(gate)
    await wait_until(lambda: running.source.detection_status()[source] == "unavailable")
    await asyncio.sleep(0.2)
    assert running.state() == "locked"
    assert await running.emitted_states() == ["active", "locked"]


async def test_bus_disconnect_fails_closed_promptly(
    other_bus: PrivateBus, run_session: StartSession, fast_restart: None
) -> None:
    await export_desktop(other_bus.address)
    running = await run_session(30.0, system=other_bus.address, session=other_bus.address)
    await wait_until(running.active)
    other_bus.kill()
    await wait_until(lambda: not running.active(), timeout=0.5)  # bez czekania na odpytanie
    unavailable = {"logind": "unavailable", "gnome": "unavailable"}
    await wait_until(lambda: running.source.detection_status() == unavailable, timeout=1.0)
    await asyncio.sleep(0.2)  # kolejne restarty bez szyny
    assert not running.active()
    assert running.source.detection_status() == unavailable


async def test_restart_emits_session_changed(
    private_bus: str, other_bus: PrivateBus, run_session: StartSession, fast_restart: None
) -> None:
    await export_desktop(private_bus, with_gnome=False)
    await export_desktop(other_bus.address, with_logind=False)
    running = await run_session(30.0, system=private_bus, session=other_bus.address)
    await wait_until(lambda: running.source.detection_status() == {"logind": "ok", "gnome": "ok"})
    assert await running.emitted_states() == ["active"]
    other_bus.kill()  # znika szyna sesji: restart źródła, potem logind sam
    await wait_until(lambda: not running.active(), timeout=1.0)
    await wait_until(running.active, timeout=1.0)
    assert await running.emitted_states() == ["unknown", "active"]
    assert running.source.detection_status() == {"logind": "ok", "gnome": "unavailable"}


async def test_restart_keeps_lock_of_lost_source(
    private_bus: str, other_bus: PrivateBus, run_session: StartSession, fast_restart: None
) -> None:
    await export_desktop(private_bus, with_gnome=False)
    gnome = await export_desktop(other_bus.address, with_logind=False)
    assert gnome.screensaver is not None
    running = await run_session(30.0, system=private_bus, session=other_bus.address)
    await wait_until(lambda: running.state() == "active")
    gnome.screensaver.set_active(True)  # blokadę zgłasza tylko GNOME
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    other_bus.kill()
    await wait_until(lambda: running.status() == TopicStatus.STALE, timeout=1.0)
    await wait_until(lambda: running.status() == TopicStatus.OK, timeout=1.0)  # po restarcie
    await wait_until(lambda: running.source.detection_status()["logind"] == "ok", timeout=1.0)
    await asyncio.sleep(0.1)
    assert running.state() == "locked"  # logind mówi „false”, ale GNOME nie odwołał blokady
    assert await running.emitted_states() == ["active", "locked"]


async def test_restart_rereads_sleep_flag(
    private_bus: str, other_bus: PrivateBus, run_session: StartSession, fast_restart: None
) -> None:
    logind = await export_desktop(private_bus, with_gnome=False)
    await export_desktop(other_bus.address, with_logind=False)
    assert logind.manager is not None
    running = await run_session(30.0, system=private_bus, session=other_bus.address)
    await wait_until(lambda: running.state() == "active" and running.probe.calls == 1)
    logind.manager.PrepareForSleep(True)
    await wait_until(lambda: running.state() == "suspending", timeout=1.0)
    logind.manager.set_preparing_for_sleep(False)  # wybudzenie, którego sygnał przepadł
    other_bus.kill()  # restart źródła
    await wait_until(lambda: running.state() == "active", timeout=1.0)
    await wait_until(lambda: running.probe.calls == 2)  # wybudzenie odświeża źródła


async def test_services_appearing_later_are_trusted(
    private_bus: str, run_session: StartSession
) -> None:
    running = await run_session(30.0, resolve_retry_s=0.05)
    await wait_until(lambda: running.source.detection_status()["gnome"] == "unavailable")
    desktop = await export_desktop(private_bus, with_logind=False)
    assert desktop.screensaver is not None
    # NameOwnerChanged trafia do kolejki źródła przed odpowiedzią na RequestName, więc
    # przed każdym późniejszym sygnałem atrapy.
    desktop.screensaver.set_active(True)  # widoczne tylko w sygnale (odpytanie za 30 s)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)


async def test_forged_unicast_signals_are_ignored(
    private_bus: str, run_session: StartSession
) -> None:
    desktop = await export_desktop(private_bus)
    running = await run_session(30.0)  # długi interwał: odpytanie nie naprawi podróbki
    await lock_both(desktop, running)
    assert await running.emitted_states() == ["active", "locked"]
    attacker = await MessageBus(bus_address=private_bus).connect()
    try:
        targets = await other_connections(attacker, desktop.bus.unique_name or "")
        assert len(targets) == 2  # szyna systemowa i szyna sesji źródła
        forged = [
            signal(
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "NameOwnerChanged",
                "sss",
                [name, desktop.bus.unique_name, attacker.unique_name],
            )
            for name in ("org.freedesktop.login1", GNOME)
        ]
        forged += [
            locked_hint_changed(SESSION_PATH, SESSION_IFACE, False),
            signal(GNOME_PATH, GNOME, "ActiveChanged", "b", [False]),
            signal(
                "/org/freedesktop/login1",
                MANAGER_IFACE,
                "SessionRemoved",
                "so",
                ["2", SESSION_PATH],
            ),
            signal("/org/freedesktop/login1", MANAGER_IFACE, "PrepareForSleep", "b", [True]),
        ]
        for target in targets:
            for message in forged:
                message.destination = target
                await attacker.send(message)
            ping = Message(
                destination=target, path="/", interface="org.freedesktop.DBus.Peer", member="Ping"
            )
            reply = await attacker.call(ping)  # odpowiedź po obsłużeniu wcześniejszych wiadomości
            assert reply is not None and reply.message_type == MessageType.METHOD_RETURN
    finally:
        attacker.disconnect()
    assert running.state() == "locked"
    assert await running.emitted_states() == []
    assert desktop.session is not None and desktop.screensaver is not None
    desktop.session.set_locked(False)  # prawdziwy właściciel nadal jest słuchany
    desktop.screensaver.set_active(False)
    await wait_until(lambda: running.state() == "active", timeout=1.0)


async def test_signals_for_other_objects_are_ignored(
    private_bus: str, run_session: StartSession
) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.manager is not None
    running = await run_session(30.0)
    await lock_both(desktop, running)
    other_session = "/org/freedesktop/login1/session/_33"
    for message in (
        locked_hint_changed(other_session, SESSION_IFACE, False),
        locked_hint_changed(SESSION_PATH, "org.freedesktop.login1.User", False),
        signal("/org/gnome/Other", GNOME, "ActiveChanged", "b", [False]),
        signal("/org/freedesktop/login1/other", MANAGER_IFACE, "PrepareForShutdown", "b", [True]),
        signal(
            "/org/freedesktop/login1", MANAGER_IFACE, "SessionRemoved", "so", ["3", other_session]
        ),
    ):
        await desktop.bus.send(message)
    # Sygnały od jednego nadawcy przychodzą po kolei: ten pokazuje, że poprzednie obsłużono.
    desktop.manager.PrepareForSleep(True)
    await wait_until(lambda: running.state() == "suspending", timeout=1.0)
    desktop.manager.PrepareForSleep(False)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    assert await running.emitted_states() == ["active", "locked", "suspending", "locked"]
