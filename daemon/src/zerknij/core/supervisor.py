"""Running data sources (spec §11): isolation, backoff, on-demand refresh."""

import asyncio
import math
import random
from abc import ABC, abstractmethod
from collections.abc import Callable
from functools import partial
from typing import Any

import structlog
from pydantic import BaseModel

from zerknij.core.clock import Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus
from zerknij.core.store import StateStore
from zerknij.core.topics import ErrorKind

log = structlog.get_logger(__name__)

POLL_TIMEOUT_S = 30.0
MAX_BACKOFF_S = 600.0
AUTH_RETRY_S = 900.0
RATE_LIMIT_DEFAULT_S = 300.0
REFRESH_MIN_INTERVAL_S = 5.0
EVENT_RESTART_MIN_S = 1.0
EVENT_RESTART_MAX_S = 60.0
STOP_TIMEOUT_S = 3.0
# 2.0**1024 raises OverflowError; already 2**32 × a 1 s interval exceeds MAX_BACKOFF_S.
MAX_BACKOFF_EXPONENT = 32


def _cancel_requested() -> bool:
    """Whether the task was cancelled from outside (stop), rather than a CancelledError leaking
    from a library.
    """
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
    """Delay before the next attempt after `failures` consecutive errors; None means: do not
    retry.
    """
    if kind == ErrorKind.CONFIG:
        return None
    if kind == ErrorKind.AUTH:
        return AUTH_RETRY_S
    if kind == ErrorKind.RATE_LIMIT:
        # 0, nan and inf carry no useful hint: 0 would give a loop without a pause, inf an eternal
        # sleep.
        if retry_after_s is None or not math.isfinite(retry_after_s) or retry_after_s <= 0:
            return RATE_LIMIT_DEFAULT_S
        return retry_after_s
    exponent = min(failures, MAX_BACKOFF_EXPONENT)
    return min(interval_s * 2.0**exponent, MAX_BACKOFF_S) * jitter


class PollingSource(ABC):
    topic: str
    # Volatile topic: memory only, no SQLite and no rebuild of `health` on a mere data change.
    volatile: bool = False

    @abstractmethod
    async def poll(self) -> BaseModel:
        """Full topic state or SourceFailure. Must not swallow CancelledError."""

    @abstractmethod
    def interval(self) -> float:
        """Seconds until the next read after a success."""


class EventSource(ABC):
    topic: str
    volatile: bool = False

    @abstractmethod
    async def run(self, ctx: "SourceContext") -> None:
        """Runs until cancelled; publishes through `ctx`. Must not swallow CancelledError."""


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
        """Waits `seconds` or less if someone requests a refresh of the topic."""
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
            # asyncio.wait, not gather: a source swallowing cancellation must not hang the shutdown.
            _, pending = await asyncio.wait(self._tasks, timeout=STOP_TIMEOUT_S)
            for task in pending:
                log.error("source_stop_timeout", task=task.get_name())
        self._tasks.clear()

    def _on_task_done(self, topic: str, task: asyncio.Task[None]) -> None:
        """Last line of defense: a source task does not end silently or with a stale `ok`."""
        if self._stopping or task not in self._tasks:
            return  # closing, or an orphan after stop() that ends after start() is called again
        if task.cancelled():
            reason = "CancelledError"
            log.error("source_task_died", topic=topic, reason=reason)
        elif (exc := task.exception()) is not None:
            reason = type(exc).__name__
            log.error("source_task_died", topic=topic, exc_info=exc)
        else:
            return  # a regular exit (config) has already been reported by store.fail
        self.store.fail(topic, ErrorKind.INTERNAL, f"Źródło zatrzymane ({reason})")

    def refresh(self, topic: str) -> bool:
        """Wakes the topic's source, at most once per 5 s. Returns False for an unknown topic."""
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
        """`interval()` for backoff; if it raises itself, the longest pause instead of the loop
        dying.
        """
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
                raise asyncio.CancelledError  # a `finally` exception must not hide stop()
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
                raise asyncio.CancelledError  # a `finally` exception must not hide stop()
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
