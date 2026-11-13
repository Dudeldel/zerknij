"""Topic state store (spec §4.1).

Full snapshots, subscriptions with coalescing, persistence of the last good state. A volatile topic
(`volatile`, e.g. `system`) lives only in memory: it does not go to SQLite and does not come back
after a restart.
"""

import asyncio
import sqlite3
from collections.abc import Callable

import structlog
from pydantic import BaseModel

from zerknij.core.clock import Clock
from zerknij.core.db import Database
from zerknij.core.topics import ErrorKind, TopicError, TopicState, TopicStatus

log = structlog.get_logger(__name__)

NOT_YET_READ = "Jeszcze nie odczytano"
RESTORED = "Dane z poprzedniego uruchomienia"


class Subscription:
    """Change subscription with coalescing: for each topic it keeps only the latest state."""

    def __init__(self, store: "StateStore") -> None:
        self._store = store
        self._pending: dict[str, TopicState] = {}
        self._ready = asyncio.Event()

    def push(self, name: str, state: TopicState) -> None:
        self._pending[name] = state
        self._ready.set()

    async def next_batch(self) -> dict[str, TopicState]:
        await self._ready.wait()
        batch, self._pending = self._pending, {}
        self._ready.clear()
        return batch

    def close(self) -> None:
        self._store.unsubscribe(self)


class StateStore:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock
        self._states: dict[str, TopicState] = {}
        self._volatile: set[str] = set()
        self._subscriptions: list[Subscription] = []
        self._listeners: list[Callable[[str, TopicState], None]] = []

    def register(
        self, name: str, *, disabled_reason: str | None = None, volatile: bool = False
    ) -> None:
        if name in self._states:
            raise ValueError(f"Temat {name} już zarejestrowany")
        if volatile:
            self._volatile.add(name)
        if disabled_reason is None:
            status, kind, message = TopicStatus.ERROR, ErrorKind.UNAVAILABLE, NOT_YET_READ
        else:
            status, kind, message = TopicStatus.DISABLED, ErrorKind.CONFIG, disabled_reason
        error = TopicError(kind=kind, message=message, since=self._clock.now())
        self._states[name] = TopicState(status=status, error=error)

    def is_volatile(self, name: str) -> bool:
        """Whether the topic lives only in memory (no write to SQLite and no `restore`)."""
        return name in self._volatile

    def restore(self) -> None:
        """Loads the last good state of registered, enabled topics as `stale`.

        Volatile topics stay in the state from `register`, even when the database has a row for them
        (e.g. from a version in which the topic was not volatile).

        Call before the sources start: it overwrites the topic's current state with the `stale`
        state. The database is a cache, so a read error does not stop startup: topics stay without
        data.
        """
        try:
            saved = self._db.load_topics()
        except sqlite3.Error:
            log.error("state_restore_failed", exc_info=True)
            return
        now = self._clock.now()
        for name, (data, updated_at) in saved.items():
            current = self._states.get(name)
            if current is None or current.status == TopicStatus.DISABLED:
                continue
            if name in self._volatile:
                continue
            state = TopicState(
                status=TopicStatus.STALE,
                updated_at=updated_at,
                data=data,
                error=TopicError(kind=ErrorKind.UNAVAILABLE, message=RESTORED, since=now),
            )
            self._set(name, state)

    def publish(self, name: str, data: BaseModel) -> None:
        """Sets the topic to `ok` with new data.

        `updated_at` is the moment of the last successful read. Subscribers are notified only when
        the status or data changed. The write to SQLite is best-effort: its error must not block the
        in-memory state or the notifications. A volatile topic is not saved.
        """
        previous = self._states[name]
        dumped = data.model_dump(mode="json")
        now = self._clock.now()
        state = TopicState(status=TopicStatus.OK, updated_at=now, data=dumped)
        if previous.status == TopicStatus.OK and previous.data == dumped:
            self._states[name] = state
            self._call_listeners(name, state)  # derived topics follow the read time too
        else:
            self._set(name, state)
        if name in self._volatile:
            return
        try:
            self._db.save_topic(name, dumped, now)
        except sqlite3.Error:
            log.warning("state_persist_failed", topic=name, exc_info=True)

    def fail(self, name: str, kind: ErrorKind, message: str) -> None:
        previous = self._states[name]
        now = self._clock.now()
        same_streak = (
            previous.status in (TopicStatus.STALE, TopicStatus.ERROR)
            and previous.error is not None
            and previous.error.kind == kind
        )
        since = previous.error.since if same_streak and previous.error else now
        error = TopicError(kind=kind, message=message, since=since)
        if previous.data is not None:
            state = TopicState(
                status=TopicStatus.STALE,
                updated_at=previous.updated_at,
                data=previous.data,
                error=error,
            )
        else:
            state = TopicState(status=TopicStatus.ERROR, error=error)
        if state != previous:
            self._set(name, state)

    def set_derived(self, name: str, state: TopicState) -> None:
        """Sets a registered derived topic (a view) to the state as given; never saved.

        Subscribers are notified only on a change; a change of `updated_at` alone is taken
        silently, as `publish` takes the same data read again. `KeyError` for an unregistered name.
        """
        previous = self._states[name]
        if state == previous:
            return
        if previous.model_copy(update={"updated_at": state.updated_at}) == state:
            self._states[name] = state
            return
        self._set(name, state)

    def add_listener(self, listener: Callable[[str, TopicState], None]) -> None:
        """A synchronous listener for derived topics, called after every state change (and after
        `publish` of the same data, whose only change is the read time).

        It runs inside the change, so it must be quick and may call `set_derived`: the listener is
        then called again with the derived topic's change. An exception from it is logged with its
        class only and does not stop the change or the other listeners.
        """
        self._listeners.append(listener)

    def get(self, name: str) -> TopicState | None:
        return self._states.get(name)

    def names(self) -> list[str]:
        return list(self._states)

    def snapshot(self) -> dict[str, TopicState]:
        return dict(self._states)

    def subscribe(self) -> Subscription:
        subscription = Subscription(self)
        self._subscriptions.append(subscription)
        return subscription

    def unsubscribe(self, subscription: Subscription) -> None:
        if subscription in self._subscriptions:
            self._subscriptions.remove(subscription)

    def _set(self, name: str, state: TopicState) -> None:
        self._states[name] = state
        for subscription in list(self._subscriptions):
            subscription.push(name, state)
        self._call_listeners(name, state)

    def _call_listeners(self, name: str, state: TopicState) -> None:
        for listener in list(self._listeners):
            try:
                listener(name, state)
            except Exception as exc:
                log.error("store_listener_failed", topic=name, error=type(exc).__name__)
