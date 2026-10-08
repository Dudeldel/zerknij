import asyncio

import pytest

from deskstation.core.events import MAX_QUEUE, EventBus
from tests.helpers.clock import FakeClock


async def test_emit_reaches_subscriber() -> None:
    clock = FakeClock()
    bus = EventBus(clock)
    subscription = bus.subscribe()
    event = bus.emit("session.changed", {"state": "locked"})
    assert await subscription.next() == event
    assert event.at == clock.now()


async def test_slow_subscriber_drops_oldest() -> None:
    bus = EventBus(FakeClock())
    subscription = bus.subscribe()
    for i in range(MAX_QUEUE + 5):
        bus.emit("x", {"i": i})
    first = await subscription.next()
    assert first.data == {"i": 5}


async def test_closed_subscription_receives_nothing() -> None:
    bus = EventBus(FakeClock())
    subscription = bus.subscribe()
    subscription.close()
    bus.emit("x", {})
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(subscription.next(), 0.05)


async def test_emit_reaches_every_subscriber() -> None:
    bus = EventBus(FakeClock())
    sub_a = bus.subscribe()
    sub_b = bus.subscribe()
    event = bus.emit("x", {})
    assert await sub_a.next() == event
    assert await sub_b.next() == event


async def test_full_subscriber_does_not_affect_others() -> None:
    bus = EventBus(FakeClock())
    sub_a = bus.subscribe()  # never reads
    sub_b = bus.subscribe()  # reads after each emit
    events = []
    for i in range(MAX_QUEUE + 10):
        event = bus.emit("x", {"i": i})
        events.append(event)
        next_b = await sub_b.next()
        assert next_b == event
    # A's first event is the oldest still retained (first not dropped)
    first_a = await sub_a.next()
    assert first_a.data == {"i": 10}


async def test_close_twice_is_safe() -> None:
    bus = EventBus(FakeClock())
    sub_a = bus.subscribe()
    sub_b = bus.subscribe()
    sub_a.close()
    sub_a.close()  # safe
    event = bus.emit("x", {})
    assert await sub_b.next() == event
