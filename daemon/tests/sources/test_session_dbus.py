"""`session` source on a private bus with fake logind and GNOME (spec §15, Appendix A)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol

import pytest
from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus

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
from zerknij.core import supervisor as supervisor_module
from zerknij.core.clock import SystemClock
from zerknij.core.db import Database
from zerknij.core.events import EventBus, EventSubscription
from zerknij.core.privacy import is_active
from zerknij.core.store import StateStore
from zerknij.core.supervisor import Supervisor
from zerknij.core.topics import TopicStatus
from zerknij.platform.linux.dbus import (
    CALL_TIMEOUT_S,
    DBUS_NAME,
    DBUS_PATH,
    call,
    wait_disconnected,
)
from zerknij.platform.linux.session_lock import RESOLVE_RETRY_S, LinuxSessionLock
from zerknij.sources.session import SessionSource

pytestmark = pytest.mark.linux_only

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
        lock = LinuxSessionLock(
            uid=UID,
            system_bus_address=system or private_bus,
            session_bus_address=session or private_bus,
            poll_s=poll_s,
            resolve_retry_s=resolve_retry_s,
            call_timeout_s=call_timeout_s,
        )
        source = SessionSource(clock, lock)
        probe = ScriptedSource("probe", [Value(n=1)], interval=3600)
        supervisor.add(source)
        supervisor.add(probe)
        running = Running(store, events.subscribe(), source, probe, supervisor)
        supervisor.start()
        started.append(running)
        # The source's first step: the platform reports its detection backends (`unavailable`
        # until the first read), before which `detection_status()` is empty.
        await asyncio.sleep(0)
        return running

    yield start
    for running in started:
        await running.supervisor.stop()


@pytest.fixture
async def other_bus() -> AsyncIterator[PrivateBus]:
    """A second bus that the test can stop (e.g. the session bus with GNOME)."""
    async with start_private_bus() as bus:
        yield bus


@pytest.fixture
def fast_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    """Source restart after a failure without the Supervisor's one-second backoff."""
    monkeypatch.setattr(supervisor_module, "EVENT_RESTART_MIN_S", 0.05)


async def hold_next_read(gate: ReplyGate) -> None:
    """Holds the next read and waits until the source sends it (an "in flight" read)."""
    gate.hold()
    await asyncio.wait_for(gate.arrived.wait(), 2.0)


async def other_connections(bus: MessageBus, *known: str) -> list[str]:
    """Unique names of the remaining bus connections, i.e. those of the `session` source."""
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
    """Waits until the logind source is ready for signals whose state does not follow from a read.

    The first successful `LockedHint` read (`logind: ok`) happens after the match rules are
    installed and after the session is identified. The `active` state alone may come from GNOME
    alone; a `SessionRemoved` sent earlier would be lost (it is only a signal, with no fallback
    read).
    """
    await wait_until(lambda: running.source.detection_status()["logind"] == "ok")


async def test_private_bus_starts_no_real_services(private_bus: str) -> None:
    """The test bus does not know system services: calling a name with no owner (e.g. GetActive
    without the GNOME fake) must not launch the real `gjs …/org.gnome.ScreenSaver`."""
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
    running = await run_session(30.0)  # long interval: the signal path works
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
    await wait_until(lambda: running.probe.calls == 2)  # unlocking refreshes the sources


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
        private_bus, display=("", "/"), sessions=[("2", UID, "user", "seat0", SESSION_PATH)]
    )
    assert desktop.session is not None
    running = await run_session(30.0)
    await wait_until(lambda: running.source.detection_status()["logind"] == "ok")
    desktop.session.set_locked(True)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)


async def test_resolve_retry_does_not_wait_for_poll(
    private_bus: str, run_session: StartSession
) -> None:
    assert RESOLVE_RETRY_S == 5.0  # spec §7.1: retry every 5 s
    desktop = await export_desktop(private_bus, with_gnome=False, display=("", "/"))
    assert desktop.manager is not None and desktop.user is not None
    manager, user = desktop.manager, desktop.user
    running = await run_session(30.0, resolve_retry_s=0.05)
    await wait_until(lambda: manager.get_user_calls >= 3, timeout=1.0)
    assert running.state() == "unknown"
    user.set_display(("2", SESSION_PATH))  # the graphical session appears later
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
    desktop.manager.PrepareForShutdown(False)  # shutdown cancelled (e.g. an inhibitor)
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
    desktop.manager.PrepareForShutdown(False)  # a cancelled shutdown does not undo the logout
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
    """Stopping right after start: the `session` task has not run yet, and the logout is kept."""
    await export_desktop(private_bus)
    running = await run_session(0.05)
    running.source.mark_logging_out()  # before the source task's first step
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
    await hold_next_read(gate)  # the in-flight read carries LockedHint=false
    desktop.session.set_locked(True)  # Super+L during the read
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    gate.release()  # the late "false" reaches the source
    await hold_next_read(gate)  # the next read went out, so the previous one has been handled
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
    """Review scenario: LockedHint arrives while GetActive has not returned yet."""
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    running = await run_session(0.05, call_timeout_s=5.0)
    await wait_until(lambda: running.state() == "active")
    gate = desktop.get_active_gate
    await hold_next_read(gate)
    desktop.session.set_locked(True)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    gate.release()  # GNOME replies "false" (the GNOME signal would arrive ~0.8 s later)
    await hold_next_read(gate)
    assert running.state() == "locked"
    assert await running.emitted_states() == ["active", "locked"]


async def test_hung_gnome_does_not_stop_logind(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    running = await run_session(0.05, call_timeout_s=0.1)
    await wait_until(lambda: running.state() == "active")
    gate = desktop.get_active_gate
    await hold_next_read(gate)  # GetActive will not return
    desktop.session.set_locked(True, emit=False)  # visible only in logind polling
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    await wait_until(lambda: running.source.detection_status()["gnome"] == "unavailable")
    await asyncio.sleep(0.3)  # several polling periods
    assert gate.calls == 1  # the hung service gets no further calls
    assert running.source.detection_status()["logind"] == "ok"


@pytest.mark.parametrize("source", ["logind", "gnome"])
async def test_timeout_keeps_reported_lock(
    private_bus: str, run_session: StartSession, source: str
) -> None:
    """One source reports the lock, the other says "false"; hanging the reporter does not unlock."""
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
    await wait_until(lambda: not running.active(), timeout=0.5)  # without waiting for polling
    unavailable = {"logind": "unavailable", "gnome": "unavailable"}
    await wait_until(lambda: running.source.detection_status() == unavailable, timeout=1.0)
    await asyncio.sleep(0.2)  # further restarts without a bus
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
    other_bus.kill()  # the session bus disappears: source restart, then logind alone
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
    gnome.screensaver.set_active(True)  # only GNOME reports the lock
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    other_bus.kill()
    await wait_until(lambda: running.status() == TopicStatus.STALE, timeout=1.0)
    await wait_until(lambda: running.status() == TopicStatus.OK, timeout=1.0)  # after the restart
    await wait_until(lambda: running.source.detection_status()["logind"] == "ok", timeout=1.0)
    await asyncio.sleep(0.1)
    assert running.state() == "locked"  # logind says "false", but GNOME has not revoked the lock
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
    logind.manager.set_preparing_for_sleep(False)  # a wake-up whose signal was lost
    other_bus.kill()  # source restart
    await wait_until(lambda: running.state() == "active", timeout=1.0)
    await wait_until(lambda: running.probe.calls == 2)  # the wake-up refreshes the sources


async def test_services_appearing_later_are_trusted(
    private_bus: str, run_session: StartSession
) -> None:
    running = await run_session(30.0, resolve_retry_s=0.05)
    await wait_until(lambda: running.source.detection_status()["gnome"] == "unavailable")
    desktop = await export_desktop(private_bus, with_logind=False)
    assert desktop.screensaver is not None
    # NameOwnerChanged reaches the source's queue before the RequestName reply, so
    # before any later fake signal.
    desktop.screensaver.set_active(True)  # visible only in the signal (polling in 30 s)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)


async def test_forged_unicast_signals_are_ignored(
    private_bus: str, run_session: StartSession
) -> None:
    desktop = await export_desktop(private_bus)
    running = await run_session(30.0)  # long interval: polling will not fix the forgery
    await lock_both(desktop, running)
    assert await running.emitted_states() == ["active", "locked"]
    attacker = await MessageBus(bus_address=private_bus).connect()
    try:
        targets = await other_connections(attacker, desktop.bus.unique_name or "")
        assert len(targets) == 2  # the system bus and the source's session bus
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
            reply = await attacker.call(ping)  # the reply after earlier messages have been handled
            assert reply is not None and reply.message_type == MessageType.METHOD_RETURN
    finally:
        attacker.disconnect()
    assert running.state() == "locked"
    assert await running.emitted_states() == []
    assert desktop.session is not None and desktop.screensaver is not None
    desktop.session.set_locked(False)  # the real owner is still listened to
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
    # Signals from one sender arrive in order: this one shows the previous ones were handled.
    desktop.manager.PrepareForSleep(True)
    await wait_until(lambda: running.state() == "suspending", timeout=1.0)
    desktop.manager.PrepareForSleep(False)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    assert await running.emitted_states() == ["active", "locked", "suspending", "locked"]
