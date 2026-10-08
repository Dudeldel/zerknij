"""Magazyn stanu tematów (spec §4.1).

Pełne migawki, subskrypcje z koalescencją, trwałość ostatniego dobrego stanu. Temat ulotny
(`volatile`, np. `system`) żyje tylko w pamięci: nie trafia do SQLite i nie wraca po restarcie.
"""

import asyncio
import sqlite3

import structlog
from pydantic import BaseModel

from deskstation.core.clock import Clock
from deskstation.core.db import Database
from deskstation.core.topics import ErrorKind, TopicError, TopicState, TopicStatus

log = structlog.get_logger(__name__)

NOT_YET_READ = "Jeszcze nie odczytano"
RESTORED = "Dane z poprzedniego uruchomienia"


class Subscription:
    """Subskrypcja zmian z koalescencją: dla każdego tematu trzyma tylko najnowszy stan."""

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
        """Czy temat żyje tylko w pamięci (bez zapisu do SQLite i bez `restore`)."""
        return name in self._volatile

    def restore(self) -> None:
        """Wczytuje ostatni dobry stan zarejestrowanych, włączonych tematów jako `stale`.

        Tematy ulotne zostają w stanie z `register`, nawet gdy baza ma ich wiersz (np. z wersji,
        w której temat nie był ulotny).

        Wywołuj przed startem źródeł: nadpisuje bieżący stan tematu stanem `stale`. Baza to pamięć
        podręczna, więc błąd odczytu nie zatrzymuje startu: tematy zostają bez danych.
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
        """Ustawia temat na `ok` z nowymi danymi.

        `updated_at` to moment ostatniego udanego odczytu. Subskrybenci dostają powiadomienie
        tylko wtedy, gdy zmienił się status lub dane. Zapis do SQLite jest po najlepszych
        chęciach: jego błąd nie może zablokować stanu w pamięci ani powiadomień. Temat ulotny
        nie jest zapisywany.
        """
        previous = self._states[name]
        dumped = data.model_dump(mode="json")
        now = self._clock.now()
        state = TopicState(status=TopicStatus.OK, updated_at=now, data=dumped)
        if previous.status == TopicStatus.OK and previous.data == dumped:
            self._states[name] = state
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
