import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

import pytest
from pydantic import BaseModel

from deskstation.core import supervisor as supervisor_module
from deskstation.core.db import Database
from deskstation.core.errors import SourceFailure
from deskstation.core.events import EventBus
from deskstation.core.privacy import is_active
from deskstation.core.store import StateStore
from deskstation.core.supervisor import (
    EventSource,
    PollingSource,
    SourceContext,
    Supervisor,
    next_delay,
)
from deskstation.core.topics import ErrorKind, TopicStatus
from tests.helpers.clock import FakeClock
from tests.helpers.sources import ScriptedSource, Value
from tests.helpers.wait import wait_until


def test_next_delay_rules() -> None:
    assert next_delay(60, 1, ErrorKind.NETWORK, None, 1.0) == 120
    assert next_delay(60, 3, ErrorKind.NETWORK, None, 1.0) == 480
    assert next_delay(60, 10, ErrorKind.NETWORK, None, 1.0) == 600
    assert next_delay(60, 1, ErrorKind.NETWORK, None, 1.1) == pytest.approx(132)
    assert next_delay(60, 1, ErrorKind.INTERNAL, None, 1.0) == 120
    assert next_delay(60, 1, ErrorKind.AUTH, None, 1.0) == 900
    assert next_delay(60, 1, ErrorKind.RATE_LIMIT, 42, 1.0) == 42
    assert next_delay(60, 1, ErrorKind.RATE_LIMIT, None, 1.0) == 300
    assert next_delay(60, 1, ErrorKind.CONFIG, None, 1.0) is None


@dataclass
class Harness:
    clock: FakeClock
    store: StateStore
    supervisor: Supervisor


@pytest.fixture
async def harness() -> AsyncIterator[Harness]:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock, rand=lambda: 1.0)
    yield Harness(clock, store, supervisor)
    await supervisor.stop()


def status(harness: Harness, topic: str) -> TopicStatus | None:
    state = harness.store.get(topic)
    return None if state is None else state.status


def error_kind(harness: Harness, topic: str) -> ErrorKind | None:
    state = harness.store.get(topic)
    return None if state is None or state.error is None else state.error.kind


def data(harness: Harness, topic: str) -> object:
    state = harness.store.get(topic)
    return None if state is None else state.data


async def test_polling_publishes_recovers_and_resets(harness: Harness) -> None:
    source = ScriptedSource(
        "t", [Value(n=1), SourceFailure(ErrorKind.NETWORK, "HTTP 503"), Value(n=2)]
    )
    harness.supervisor.add(source)
    seen: list[TopicStatus] = []
    subscription = harness.store.subscribe()
    harness.supervisor.start()
    while True:
        batch = await asyncio.wait_for(subscription.next_batch(), 2)
        seen.append(batch["t"].status)
        if batch["t"].data == {"n": 2}:
            break
    assert TopicStatus.STALE in seen
    assert seen[-1] == TopicStatus.OK


async def test_config_failure_stops_source(harness: Harness) -> None:
    source = ScriptedSource("t", [SourceFailure(ErrorKind.CONFIG, "Zła konfiguracja")])
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: error_kind(harness, "t") == ErrorKind.CONFIG)
    await asyncio.sleep(0.05)
    assert source.calls == 1


async def test_unexpected_exception_is_internal(harness: Harness) -> None:
    source = ScriptedSource("t", [RuntimeError("wybuch")])
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: error_kind(harness, "t") == ErrorKind.INTERNAL)
    state = harness.store.get("t")
    assert state is not None and state.error is not None
    assert state.status == TopicStatus.ERROR
    assert state.error.message == "Nieoczekiwany błąd (RuntimeError)"
    assert "wybuch" not in state.error.message


async def test_refresh_wakes_source_at_most_every_5_s(harness: Harness) -> None:
    source = ScriptedSource("t", [Value(n=1)], interval=3600)
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: source.calls == 1)
    assert harness.supervisor.refresh("t") is True
    await wait_until(lambda: source.calls == 2)
    harness.supervisor.refresh("t")
    await asyncio.sleep(0.05)
    assert source.calls == 2
    harness.clock.advance(5)
    harness.supervisor.refresh("t")
    await wait_until(lambda: source.calls == 3)


async def test_refresh_unknown_topic(harness: Harness) -> None:
    assert harness.supervisor.refresh("nieznany") is False


class CrashOnceSource(EventSource):
    topic = "e"

    def __init__(self) -> None:
        self.runs = 0

    async def run(self, ctx: SourceContext) -> None:
        self.runs += 1
        if self.runs == 1:
            raise RuntimeError("pierwsze uruchomienie")
        n = 0
        while True:
            n += 1
            ctx.publish(Value(n=n))
            await ctx.sleep(3600)


async def test_event_source_restarts_and_ctx_sleep_wakes(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(supervisor_module, "EVENT_RESTART_MIN_S", 0.01)
    source = CrashOnceSource()
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: status(harness, "e") == TopicStatus.OK)
    assert source.runs == 2
    harness.supervisor.refresh("e")
    await wait_until(lambda: data(harness, "e") == {"n": 2})


class SecretCrashSource(EventSource):
    topic = "e"

    async def run(self, ctx: SourceContext) -> None:
        raise RuntimeError("SEKRET")


async def test_event_source_unexpected_exception_hides_message(harness: Harness) -> None:
    harness.supervisor.add(SecretCrashSource())
    harness.supervisor.start()
    await wait_until(lambda: error_kind(harness, "e") == ErrorKind.INTERNAL)
    state = harness.store.get("e")
    assert state is not None and state.error is not None
    assert state.error.message == "Nieoczekiwany błąd (RuntimeError)"
    assert "SEKRET" not in state.error.message


async def test_stop_cancels_all_sources(harness: Harness) -> None:
    source = ScriptedSource("t", [Value(n=1)], interval=3600)
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: source.calls == 1)
    await harness.supervisor.stop()
    harness.supervisor.refresh("t")
    await asyncio.sleep(0.05)
    assert source.calls == 1


def test_next_delay_is_total() -> None:
    assert next_delay(60, 10_000, ErrorKind.NETWORK, None, 1.0) == 600
    for retry_after in (0.0, -5.0, float("nan"), float("inf")):
        assert next_delay(60, 1, ErrorKind.RATE_LIMIT, retry_after, 1.0) == 300


class FlakyInterval(PollingSource):
    """Pierwsze `interval()` rzuca: błąd po udanym odczycie nie może zabić pętli."""

    topic = "t"

    def __init__(self) -> None:
        self.intervals = 0

    async def poll(self) -> BaseModel:
        return Value(n=self.intervals)

    def interval(self) -> float:
        self.intervals += 1
        if self.intervals == 1:
            raise RuntimeError("interval")
        return 0.001


async def test_interval_error_is_internal_and_loop_survives(harness: Harness) -> None:
    seen: list[ErrorKind | None] = []
    subscription = harness.store.subscribe()
    harness.supervisor.add(FlakyInterval())
    harness.supervisor.start()
    while status(harness, "t") != TopicStatus.OK or error_kind(harness, "t") is not None:
        batch = await asyncio.wait_for(subscription.next_batch(), 2)
        seen.append(None if batch["t"].error is None else batch["t"].error.kind)
    assert ErrorKind.INTERNAL in seen


class NotAModel(PollingSource):
    """Pierwszy odczyt zwraca słownik zamiast modelu: `publish` rzuca."""

    topic = "t"

    def __init__(self) -> None:
        self.calls = 0

    async def poll(self) -> BaseModel:
        self.calls += 1
        return {"n": 1} if self.calls == 1 else Value(n=2)  # type: ignore[return-value]

    def interval(self) -> float:
        return 0.001


async def test_publish_error_is_internal_and_loop_survives(harness: Harness) -> None:
    harness.supervisor.add(NotAModel())
    harness.supervisor.start()
    await wait_until(lambda: data(harness, "t") == {"n": 2})
    assert status(harness, "t") == TopicStatus.OK


class StrayCancelOnce(EventSource):
    topic = "session"

    def __init__(self) -> None:
        self.runs = 0

    async def run(self, ctx: SourceContext) -> None:
        self.runs += 1
        ctx.publish(Value(n=self.runs))
        if self.runs == 1:
            raise asyncio.CancelledError  # wyciek z biblioteki, nie stop()
        await ctx.sleep(3600)


async def test_stray_cancel_restarts_event_source(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(supervisor_module, "EVENT_RESTART_MIN_S", 0.01)
    source = StrayCancelOnce()
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(
        lambda: (
            data(harness, "session") == {"n": 2} and status(harness, "session") == TopicStatus.OK
        )
    )
    assert source.runs == 2


class Active(BaseModel):
    state: str


async def test_task_death_fails_topic_closed(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(topic: str, seconds: float) -> None:
        raise RuntimeError("błąd w samym Supervisorze")

    # Pętla umiera po udanym odczycie, gdy temat ma jeszcze świeże `ok` i `active`.
    monkeypatch.setattr(harness.supervisor, "sleep_or_wake", broken)
    source = ScriptedSource("session", [Active(state="active")])
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: error_kind(harness, "session") == ErrorKind.INTERNAL)
    state = harness.store.get("session")
    assert state is not None and state.error is not None
    assert state.error.message == "Źródło zatrzymane (RuntimeError)"
    assert not is_active(state)
    assert source.calls == 1


async def test_external_task_cancel_fails_topic_closed(harness: Harness) -> None:
    source = ScriptedSource("session", [Active(state="active")], interval=3600)
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: is_active(harness.store.get("session")))
    (task,) = [t for t in asyncio.all_tasks() if t.get_name() == "source:session"]
    task.cancel()  # spoza Supervisora, nie przez stop()
    await wait_until(lambda: error_kind(harness, "session") == ErrorKind.INTERNAL)
    state = harness.store.get("session")
    assert state is not None and state.error is not None
    assert state.error.message == "Źródło zatrzymane (CancelledError)"
    assert not is_active(state)


class IgnoresCancel(PollingSource):
    """Po anulowaniu sprząta, dopóki test nie zwolni `release`: dłużej niż limit zatrzymania."""

    topic = "t"

    def __init__(self) -> None:
        self.entered = False
        self.release = asyncio.Event()

    async def poll(self) -> BaseModel:
        self.entered = True
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            await self.release.wait()
            raise
        raise AssertionError

    def interval(self) -> float:
        return 3600


async def test_stop_is_bounded(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(supervisor_module, "STOP_TIMEOUT_S", 0.05)
    source = IgnoresCancel()
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: source.entered)
    (task,) = harness.supervisor._tasks
    await asyncio.wait_for(harness.supervisor.stop(), 1)
    assert not task.done()
    source.release.set()
    await asyncio.wait({task}, timeout=1)
    assert task.cancelled()


async def test_orphan_after_stop_does_not_fail_restarted_topic(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(supervisor_module, "STOP_TIMEOUT_S", 0.05)
    source = IgnoresCancel()
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: source.entered)
    (orphan,) = harness.supervisor._tasks
    await harness.supervisor.stop()
    harness.supervisor.start()  # ponowny start, zanim sierota skończy sprzątanie
    source.release.set()
    await asyncio.wait({orphan}, timeout=1)
    await asyncio.sleep(0)
    assert error_kind(harness, "t") == ErrorKind.UNAVAILABLE  # nadal "jeszcze nie odczytano"


class PollingErrorOnCancel(PollingSource):
    """Sprzątanie po anulowaniu rzuca OSError, np. zamknięcie połączenia."""

    topic = "t"

    def __init__(self, entered: asyncio.Event) -> None:
        self._entered = entered

    async def poll(self) -> BaseModel:
        self._entered.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            raise OSError("zamknięcie połączenia") from None
        raise AssertionError

    def interval(self) -> float:
        return 3600


class EventErrorOnCancel(EventSource):
    topic = "t"

    def __init__(self, entered: asyncio.Event) -> None:
        self._entered = entered

    async def run(self, ctx: SourceContext) -> None:
        self._entered.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            raise OSError("zamknięcie połączenia") from None


@pytest.mark.parametrize("factory", [PollingErrorOnCancel, EventErrorOnCancel])
async def test_error_during_cancel_does_not_hide_stop(
    harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
    factory: Callable[[asyncio.Event], PollingSource | EventSource],
) -> None:
    monkeypatch.setattr(supervisor_module, "STOP_TIMEOUT_S", 0.05)
    entered = asyncio.Event()
    harness.supervisor.add(factory(entered))
    harness.supervisor.start()
    await asyncio.wait_for(entered.wait(), 1)
    (task,) = harness.supervisor._tasks
    await harness.supervisor.stop()
    assert task.cancelled()


def spy_next_delay(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[float, int, ErrorKind, float | None, float]]:
    """Podmienia `next_delay`: zapisuje argumenty, a zamiast realnego opóźnienia daje 1 ms."""
    calls: list[tuple[float, int, ErrorKind, float | None, float]] = []
    real = supervisor_module.next_delay

    def spy(
        interval_s: float,
        failures: int,
        kind: ErrorKind,
        retry_after_s: float | None,
        jitter: float,
    ) -> float | None:
        calls.append((interval_s, failures, kind, retry_after_s, jitter))
        return None if real(interval_s, failures, kind, retry_after_s, jitter) is None else 0.001

    monkeypatch.setattr(supervisor_module, "next_delay", spy)
    return calls


async def test_backoff_inputs_and_reset(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = spy_next_delay(monkeypatch)
    script: list[BaseModel | Exception] = [
        SourceFailure(ErrorKind.NETWORK, "a"),
        SourceFailure(ErrorKind.RATE_LIMIT, "b", retry_after_s=42),
        Value(n=1),
        SourceFailure(ErrorKind.NETWORK, "c"),
        Value(n=2),
    ]
    harness.supervisor.add(ScriptedSource("t", script))
    harness.supervisor.start()
    await wait_until(lambda: data(harness, "t") == {"n": 2})
    assert calls == [
        (0.001, 1, ErrorKind.NETWORK, None, 1.0),
        (0.001, 2, ErrorKind.RATE_LIMIT, 42, 1.0),
        (0.001, 1, ErrorKind.NETWORK, None, 1.0),
    ]


class BrokenInterval(PollingSource):
    topic = "t"

    async def poll(self) -> BaseModel:
        raise SourceFailure(ErrorKind.NETWORK, "HTTP 503")

    def interval(self) -> float:
        raise RuntimeError("interval")


async def test_backoff_base_falls_back_when_interval_raises(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = spy_next_delay(monkeypatch)
    harness.supervisor.add(BrokenInterval())
    harness.supervisor.start()
    await wait_until(lambda: len(calls) >= 2)
    assert {interval_s for interval_s, *_ in calls} == {supervisor_module.MAX_BACKOFF_S}
    assert error_kind(harness, "t") == ErrorKind.NETWORK


class ConfigFailSource(EventSource):
    topic = "e"

    def __init__(self) -> None:
        self.runs = 0

    async def run(self, ctx: SourceContext) -> None:
        self.runs += 1
        raise SourceFailure(ErrorKind.CONFIG, "Zła konfiguracja")


async def test_event_source_stops_on_config_failure(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(supervisor_module, "EVENT_RESTART_MIN_S", 0.01)
    source = ConfigFailSource()
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: error_kind(harness, "e") == ErrorKind.CONFIG)
    await asyncio.sleep(0.05)
    assert source.runs == 1
    assert error_kind(harness, "e") == ErrorKind.CONFIG


class ReturnsOnceSource(EventSource):
    topic = "e"

    def __init__(self, store: StateStore) -> None:
        self._store = store
        self.runs = 0
        self.state_at_restart: str | None = None

    async def run(self, ctx: SourceContext) -> None:
        self.runs += 1
        if self.runs == 1:
            return
        state = self._store.get("e")
        self.state_at_restart = (
            None if state is None or state.error is None else state.error.message
        )
        ctx.publish(Value(n=1))
        await ctx.sleep(3600)


async def test_event_source_restarts_after_normal_return(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(supervisor_module, "EVENT_RESTART_MIN_S", 0.01)
    source = ReturnsOnceSource(harness.store)
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: status(harness, "e") == TopicStatus.OK)
    assert source.runs == 2
    assert source.state_at_restart == "Źródło zakończyło się niespodziewanie"


class VolatileSource(ScriptedSource):
    volatile = True


def test_add_registers_volatile_topic(harness: Harness) -> None:
    harness.supervisor.add(VolatileSource("v", [Value(n=1)]))
    harness.supervisor.add(ScriptedSource("t", [Value(n=1)]))
    assert harness.store.is_volatile("v") is True
    assert harness.store.is_volatile("t") is False
