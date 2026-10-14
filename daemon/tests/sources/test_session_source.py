"""`session` source without DBus: a fake `SessionLock` drives the `SessionLockSink`."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest

from tests.helpers.sources import ScriptedSource, Value
from tests.helpers.wait import wait_until
from zerknij.core import supervisor as supervisor_module
from zerknij.core.checks import Check
from zerknij.core.clock import SystemClock
from zerknij.core.db import Database
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus, EventSubscription
from zerknij.core.store import StateStore
from zerknij.core.supervisor import Supervisor
from zerknij.core.topics import ErrorKind
from zerknij.platform.session_lock import SessionLock, SessionLockError, SessionLockSink
from zerknij.sources.session import SessionSource


class FakeLock:
    """Hands the sink to the test and waits until cancelled."""

    def __init__(self, error: SessionLockError | None = None) -> None:
        self.sink: SessionLockSink | None = None
        self.lock_calls = 0
        self._error = error

    async def run(self, sink: SessionLockSink) -> None:
        self.sink = sink
        await asyncio.Event().wait()

    async def lock(self) -> None:
        self.lock_calls += 1
        if self._error is not None:
            raise self._error

    async def diagnose(self) -> list[Check]:
        return []


@dataclass
class Running:
    store: StateStore
    events: EventSubscription
    source: SessionSource
    lock: FakeLock
    probe: ScriptedSource

    def state(self) -> str | None:
        topic = self.store.get("session")
        return None if topic is None or topic.data is None else str(topic.data["state"])

    @property
    def sink(self) -> SessionLockSink:
        assert self.lock.sink is not None
        return self.lock.sink


@pytest.fixture
async def running() -> AsyncIterator[Running]:
    clock = SystemClock()
    store = StateStore(Database(None), clock)
    events = EventBus(clock)
    supervisor = Supervisor(store, events, clock)
    lock = FakeLock()
    source = SessionSource(clock, lock)
    probe = ScriptedSource("probe", [Value(n=1)], interval=3600)
    supervisor.add(source)
    supervisor.add(probe)
    subscription = events.subscribe()
    supervisor.start()
    try:
        await wait_until(lambda: lock.sink is not None and probe.calls == 1)
        yield Running(store, subscription, source, lock, probe)
    finally:
        await supervisor.stop()


def test_fake_lock_satisfies_the_protocol() -> None:
    lock: SessionLock = FakeLock()
    sink: SessionLockSink = SessionSource(SystemClock(), lock)
    assert sink is not None


async def test_starts_unknown(running: Running) -> None:
    assert running.state() == "unknown"


async def test_lock_input_publishes_locked_and_emits(running: Running) -> None:
    running.sink.set_inputs(session_locked=True)
    assert running.state() == "locked"
    event = await asyncio.wait_for(running.events.next(), 1.0)
    assert (event.kind, event.data) == ("session.changed", {"state": "locked"})


async def test_screensaver_alone_locks(running: Running) -> None:
    running.sink.set_inputs(session_locked=None, screensaver_active=True)
    assert running.state() == "locked"


async def test_unlock_refreshes_all_sources(running: Running) -> None:
    running.sink.set_inputs(session_locked=False, screensaver_active=False)
    assert running.state() == "active"
    running.sink.set_inputs(session_locked=True)
    assert running.state() == "locked"
    running.sink.set_inputs(session_locked=False)
    assert running.state() == "active"
    await wait_until(lambda: running.probe.calls == 2)


async def test_detection_report_shows_in_status(running: Running) -> None:
    running.sink.report_detection("x", False)
    assert running.source.detection_status() == {"x": "unavailable"}
    running.sink.report_detection("x", True)
    assert running.source.detection_status() == {"x": "ok"}


async def test_lock_delegates_to_the_capability() -> None:
    lock = FakeLock()
    await SessionSource(SystemClock(), lock).lock()
    assert lock.lock_calls == 1


async def test_lock_propagates_session_lock_error() -> None:
    lock = FakeLock(SessionLockError("Blokada ekranu: brak sesji graficznej"))
    with pytest.raises(SessionLockError) as excinfo:
        await SessionSource(SystemClock(), lock).lock()
    assert excinfo.value.message == "Blokada ekranu: brak sesji graficznej"


class FailingOnceLock:
    """First run: sets the given inputs and fails; later runs never touch the sink.

    Unlike `LinuxSessionLock` it does not apply `after_loss` on a restart, so the fail-closed reset
    has to come from the source itself.
    """

    def __init__(self, **inputs: bool | None) -> None:
        self.inputs = inputs
        self.runs = 0

    async def run(self, sink: SessionLockSink) -> None:
        self.runs += 1
        if self.runs == 1:
            sink.set_inputs(**self.inputs)
            raise SourceFailure(ErrorKind.UNAVAILABLE, "Utracono połączenie")
        await asyncio.Event().wait()

    async def lock(self) -> None:
        raise AssertionError("not used")

    async def diagnose(self) -> list[Check]:
        return []


class RecordingStore(StateStore):
    """Remembers every `session` publish and failure in order."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.history: list[str] = []

    def publish(self, name: str, data: Any) -> None:
        super().publish(name, data)
        if name == "session":
            self.history.append(str(data.state))

    def fail(self, name: str, kind: ErrorKind, message: str) -> None:
        super().fail(name, kind, message)
        if name == "session":
            self.history.append("<failure>")


async def restart_after(monkeypatch: pytest.MonkeyPatch, **inputs: bool | None) -> RecordingStore:
    """Runs the source until the restart after a failure; returns the store."""
    monkeypatch.setattr(supervisor_module, "EVENT_RESTART_MIN_S", 0.01)
    clock = SystemClock()
    store = RecordingStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    lock = FailingOnceLock(**inputs)
    supervisor.add(SessionSource(clock, lock))
    supervisor.start()
    try:
        await wait_until(lambda: lock.runs == 2)
    finally:
        await supervisor.stop()
    return store


def published_after_failure(store: RecordingStore) -> list[str]:
    return store.history[store.history.index("<failure>") + 1 :]


async def test_restart_turns_active_into_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    store = await restart_after(monkeypatch, session_locked=False, screensaver_active=False)
    assert "active" in store.history
    assert published_after_failure(store) == ["unknown"]


async def test_restart_keeps_reported_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    store = await restart_after(monkeypatch, session_locked=True, screensaver_active=False)
    assert published_after_failure(store) == ["locked"]
