"""Zdarzenia chwilowe (spec §5.5)."""

import asyncio
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from deskstation.core.clock import Clock

MAX_QUEUE = 100


class Event(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: str
    at: datetime
    data: dict[str, Any]


class EventSubscription:
    def __init__(self, bus: "EventBus") -> None:
        self._bus = bus
        self._queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=MAX_QUEUE)

    def push(self, event: Event) -> None:
        if self._queue.full():
            self._queue.get_nowait()  # wolny odbiorca traci najstarsze zdarzenia
        self._queue.put_nowait(event)

    async def next(self) -> Event:
        return await self._queue.get()

    def close(self) -> None:
        self._bus.unsubscribe(self)


class EventBus:
    """Szyna zdarzeń chwilowych.

    `emit` wywołuj tylko z wątku pętli zdarzeń (kolejki to `asyncio.Queue`). Zdarzenia niosą
    surową treść: rzutuj je przez `PrivacyGate` przy dostarczeniu, nie przy emisji.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._subscriptions: list[EventSubscription] = []

    def emit(self, kind: str, data: dict[str, Any]) -> Event:
        event = Event(kind=kind, at=self._clock.now(), data=data)
        for subscription in list(self._subscriptions):
            subscription.push(event)
        return event

    def subscribe(self) -> EventSubscription:
        subscription = EventSubscription(self)
        self._subscriptions.append(subscription)
        return subscription

    def unsubscribe(self, subscription: EventSubscription) -> None:
        if subscription in self._subscriptions:
            self._subscriptions.remove(subscription)
