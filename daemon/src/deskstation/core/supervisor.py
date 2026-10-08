"""Uruchamianie źródeł danych (spec §11): izolacja, backoff, odświeżanie na żądanie."""

import asyncio
import math
import random
from abc import ABC, abstractmethod
from collections.abc import Callable
from functools import partial
from typing import Any

import structlog
from pydantic import BaseModel

from deskstation.core.clock import Clock
from deskstation.core.errors import SourceFailure
from deskstation.core.events import EventBus
from deskstation.core.store import StateStore
from deskstation.core.topics import ErrorKind

log = structlog.get_logger(__name__)

POLL_TIMEOUT_S = 30.0
MAX_BACKOFF_S = 600.0
AUTH_RETRY_S = 900.0
RATE_LIMIT_DEFAULT_S = 300.0
REFRESH_MIN_INTERVAL_S = 5.0
EVENT_RESTART_MIN_S = 1.0
EVENT_RESTART_MAX_S = 60.0
STOP_TIMEOUT_S = 3.0
# 2.0**1024 rzuca OverflowError; już 2**32 × interwał od 1 s przekracza MAX_BACKOFF_S.
MAX_BACKOFF_EXPONENT = 32


def _cancel_requested() -> bool:
    """Czy zadanie anulowano z zewnątrz (stop), a nie wyciekł CancelledError z biblioteki."""
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


def _crashed(topic: str, exc: BaseException) -> SourceFailure:
    log.error("source_crashed", topic=topic, exc_info=exc)
    return SourceFailure(ErrorKind.INTERNAL, f"Nieoczekiwany błąd ({type(exc).__name__})")


def next_delay(
    interval_s: float,
    failures: int,
    kind: ErrorKind,
    retry_after_s: float | None,
    jitter: float,
) -> float | None:
    """Opóźnienie kolejnej próby po `failures` kolejnych błędach; None oznacza: nie ponawiaj."""
    if kind == ErrorKind.CONFIG:
        return None
    if kind == ErrorKind.AUTH:
        return AUTH_RETRY_S
    if kind == ErrorKind.RATE_LIMIT:
        # 0, nan i inf nie niosą użytecznej wskazówki: 0 dałoby pętlę bez pauzy, inf wieczny sen.
        if retry_after_s is None or not math.isfinite(retry_after_s) or retry_after_s <= 0:
            return RATE_LIMIT_DEFAULT_S
        return retry_after_s
    exponent = min(failures, MAX_BACKOFF_EXPONENT)
    return min(interval_s * 2.0**exponent, MAX_BACKOFF_S) * jitter


class PollingSource(ABC):
    topic: str
    # Temat ulotny: tylko w pamięci, bez SQLite i bez przebudowy `health` po samej zmianie danych.
    volatile: bool = False

    @abstractmethod
    async def poll(self) -> BaseModel:
        """Pełny stan tematu albo SourceFailure. Nie może połykać CancelledError."""

    @abstractmethod
    def interval(self) -> float:
        """Sekundy do następnego odczytu po sukcesie."""


class EventSource(ABC):
    topic: str
    volatile: bool = False

    @abstractmethod
    async def run(self, ctx: "SourceContext") -> None:
        """Działa aż do anulowania; publikuje przez `ctx`. Nie może połykać CancelledError."""


class SourceContext:
    def __init__(self, supervisor: "Supervisor", topic: str) -> None:
        self._supervisor = supervisor
        self.topic = topic

    @property
    def clock(self) -> Clock:
        return self._supervisor.clock

    def publish(self, data: BaseModel) -> None:
        self._supervisor.store.publish(self.topic, data)

    def fail(self, kind: ErrorKind, message: str) -> None:
        self._supervisor.store.fail(self.topic, kind, message)

    def emit(self, kind: str, data: dict[str, Any]) -> None:
        self._supervisor.events.emit(kind, data)

    def request_refresh_all(self) -> None:
        self._supervisor.refresh_all()

    async def sleep(self, seconds: float) -> None:
        """Czeka `seconds` albo krócej, jeśli ktoś zażąda odświeżenia tematu."""
        await self._supervisor.sleep_or_wake(self.topic, seconds)


class Supervisor:
    def __init__(
        self,
        store: StateStore,
        events: EventBus,
        clock: Clock,
        *,
        rand: Callable[[], float] = lambda: random.uniform(0.9, 1.1),
    ) -> None:
        self.store = store
        self.events = events
        self.clock = clock
        self._rand = rand
        self._sources: list[PollingSource | EventSource] = []
        self._wake: dict[str, asyncio.Event] = {}
        self._last_refresh: dict[str, float] = {}
        self._tasks: list[asyncio.Task[None]] = []
        self._stopping = False

    def add(self, source: PollingSource | EventSource) -> None:
        self.store.register(source.topic, volatile=source.volatile)
        self._sources.append(source)
        self._wake[source.topic] = asyncio.Event()

    def topics(self) -> list[str]:
        return list(self._wake)

    def start(self) -> None:
        self._stopping = False
        for source in self._sources:
            if isinstance(source, PollingSource):
                coro = self._run_polling(source)
            else:
                coro = self._run_event(source)
            task = asyncio.create_task(coro, name=f"source:{source.topic}")
            task.add_done_callback(partial(self._on_task_done, source.topic))
            self._tasks.append(task)

    async def stop(self) -> None:
        self._stopping = True
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            # asyncio.wait, nie gather: źródło połykające anulowanie nie może zawiesić zamknięcia.
            _, pending = await asyncio.wait(self._tasks, timeout=STOP_TIMEOUT_S)
            for task in pending:
                log.error("source_stop_timeout", task=task.get_name())
        self._tasks.clear()

    def _on_task_done(self, topic: str, task: asyncio.Task[None]) -> None:
        """Ostatnia linia obrony: zadanie źródła nie kończy się po cichu ani z nieaktualnym `ok`."""
        if self._stopping or task not in self._tasks:
            return  # zamykanie albo sierota po stop(), która kończy się po ponownym start()
        if task.cancelled():
            reason = "CancelledError"
            log.error("source_task_died", topic=topic, reason=reason)
        elif (exc := task.exception()) is not None:
            reason = type(exc).__name__
            log.error("source_task_died", topic=topic, exc_info=exc)
        else:
            return  # zwykłe wyjście (config) zostało już zgłoszone przez store.fail
        self.store.fail(topic, ErrorKind.INTERNAL, f"Źródło zatrzymane ({reason})")

    def refresh(self, topic: str) -> bool:
        """Budzi źródło tematu, najwyżej raz na 5 s. Zwraca False dla nieznanego tematu."""
        wake = self._wake.get(topic)
        if wake is None:
            return False
        now = self.clock.monotonic()
        last = self._last_refresh.get(topic)
        if last is not None and now - last < REFRESH_MIN_INTERVAL_S:
            return True
        self._last_refresh[topic] = now
        wake.set()
        return True

    def refresh_all(self) -> None:
        for topic in self._wake:
            self.refresh(topic)

    async def sleep_or_wake(self, topic: str, seconds: float) -> None:
        wake = self._wake[topic]
        try:
            await asyncio.wait_for(wake.wait(), timeout=seconds)
        except TimeoutError:
            pass
        wake.clear()

    def _backoff_base(self, source: PollingSource) -> float:
        """`interval()` do backoffu; jeśli sam rzuca, najdłuższa przerwa zamiast śmierci pętli."""
        try:
            return source.interval()
        except Exception:
            return MAX_BACKOFF_S

    async def _run_polling(self, source: PollingSource) -> None:
        failures = 0
        while True:
            failure: SourceFailure
            try:
                data = await asyncio.wait_for(source.poll(), timeout=POLL_TIMEOUT_S)
                self.store.publish(source.topic, data)
                interval = source.interval()
            except SourceFailure as exc:
                failure = exc
            except TimeoutError:
                failure = SourceFailure(
                    ErrorKind.NETWORK, f"Brak odpowiedzi w {POLL_TIMEOUT_S:.0f} s"
                )
            except asyncio.CancelledError as exc:
                if _cancel_requested():
                    raise
                failure = _crashed(source.topic, exc)
            except Exception as exc:
                failure = _crashed(source.topic, exc)
            else:
                failures = 0
                await self.sleep_or_wake(source.topic, interval)
                continue
            if _cancel_requested():
                raise asyncio.CancelledError  # wyjątek z `finally` źródła nie zasłania stop()
            failures += 1
            self.store.fail(source.topic, failure.kind, failure.message)
            log.warning(
                "source_failed",
                topic=source.topic,
                kind=str(failure.kind),
                error=failure.message,
                failures=failures,
            )
            delay = next_delay(
                self._backoff_base(source),
                failures,
                failure.kind,
                failure.retry_after_s,
                self._rand(),
            )
            if delay is None:
                log.error("source_stopped", topic=source.topic, error=failure.message)
                return
            await self.sleep_or_wake(source.topic, delay)

    async def _run_event(self, source: EventSource) -> None:
        ctx = SourceContext(self, source.topic)
        delay = EVENT_RESTART_MIN_S
        while True:
            started = self.clock.monotonic()
            failure: SourceFailure
            try:
                await source.run(ctx)
                failure = SourceFailure(ErrorKind.INTERNAL, "Źródło zakończyło się niespodziewanie")
            except SourceFailure as exc:
                failure = exc
            except asyncio.CancelledError as exc:
                if _cancel_requested():
                    raise
                failure = _crashed(source.topic, exc)
            except Exception as exc:
                failure = _crashed(source.topic, exc)
            if _cancel_requested():
                raise asyncio.CancelledError  # wyjątek z `finally` źródła nie zasłania stop()
            self.store.fail(source.topic, failure.kind, failure.message)
            log.warning(
                "source_failed", topic=source.topic, kind=str(failure.kind), error=failure.message
            )
            if failure.kind == ErrorKind.CONFIG:
                log.error("source_stopped", topic=source.topic, error=failure.message)
                return
            if self.clock.monotonic() - started > EVENT_RESTART_MAX_S:
                delay = EVENT_RESTART_MIN_S
            await asyncio.sleep(delay)
            delay = min(delay * 2, EVENT_RESTART_MAX_S)
