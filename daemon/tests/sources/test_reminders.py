import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta

from tests.helpers.clock import FakeClock
from zerknij.core.clock import TZ
from zerknij.core.events import EventBus, EventSubscription
from zerknij.sources.calendar import CalendarEvent
from zerknij.sources.reminders import ReminderKey, ReminderScheduler, plan_reminders


def meeting(
    clock: FakeClock, in_s: float, *, id: str = "e1", length_s: float = 1800
) -> CalendarEvent:
    start = clock.now() + timedelta(seconds=in_s)
    return CalendarEvent(
        id=id,
        title="Daily",
        start=start,
        end=start + timedelta(seconds=length_s),
        meet_url="https://meet.google.com/aaa-bbbb-ccc",
        organizer=None,
        my_response="accepted",
        ongoing=in_s <= 0,
    )


def key(event: CalendarEvent, minutes: int) -> ReminderKey:
    return (event.id, event.start.isoformat(), minutes)


def test_plan_future_thresholds_are_scheduled() -> None:
    clock = FakeClock()
    event = meeting(clock, 600)
    plan = plan_reminders([event], [5, 1], set(), clock.now())
    assert plan.fire_now == []
    assert [(delay, k) for delay, k, _ in plan.later] == [
        (300, key(event, 5)),
        (540, key(event, 1)),
    ]
    assert plan.mark == set()


def test_plan_past_threshold_fires_once_and_schedules_rest() -> None:
    clock = FakeClock()
    event = meeting(clock, 180)
    plan = plan_reminders([event], [5, 1], set(), clock.now())
    assert [k for k, _ in plan.fire_now] == [key(event, 5)]
    assert plan.mark == {key(event, 5)}
    assert [(delay, k) for delay, k, _ in plan.later] == [(120, key(event, 1))]


def test_plan_fires_only_nearest_of_several_past_thresholds() -> None:
    clock = FakeClock()
    event = meeting(clock, 30)
    plan = plan_reminders([event], [5, 1], set(), clock.now())
    assert [k for k, _ in plan.fire_now] == [key(event, 1)]
    assert plan.mark == {key(event, 5), key(event, 1)}
    assert plan.later == []


def test_plan_ignores_already_fired_past_thresholds() -> None:
    clock = FakeClock()
    event = meeting(clock, 30)
    plan = plan_reminders([event], [5, 1], {key(event, 5)}, clock.now())
    assert [k for k, _ in plan.fire_now] == [key(event, 1)]
    plan = plan_reminders([event], [5, 1], {key(event, 5), key(event, 1)}, clock.now())
    assert plan.fire_now == []
    assert plan.later == []


def test_plan_with_same_fired_set_has_nothing_new() -> None:
    clock = FakeClock()
    event = meeting(clock, 30)
    first = plan_reminders([event], [5, 1], set(), clock.now())
    second = plan_reminders([event], [5, 1], set(first.mark), clock.now())
    assert second.fire_now == []
    assert second.later == []


def test_plan_moved_meeting_gets_new_reminders() -> None:
    clock = FakeClock()
    event = meeting(clock, 30)
    fired = {key(event, 5), key(event, 1)}
    moved = meeting(clock, 30 + 3600)
    plan = plan_reminders([moved], [5, 1], fired, clock.now())
    assert plan.fire_now == []
    assert [(delay, k) for delay, k, _ in plan.later] == [
        (3600 + 30 - 300, key(moved, 5)),
        (3600 + 30 - 60, key(moved, 1)),
    ]


def test_plan_ongoing_or_started_meeting_gets_nothing() -> None:
    clock = FakeClock()
    plan = plan_reminders(
        [meeting(clock, -60), meeting(clock, 0, id="e2")], [5, 1], set(), clock.now()
    )
    assert plan.fire_now == []
    assert plan.later == []
    assert plan.mark == set()


def test_plan_threshold_exactly_now_counts_as_past() -> None:
    clock = FakeClock()
    plan = plan_reminders([meeting(clock, 300)], [5, 1], set(), clock.now())
    assert len(plan.fire_now) == 1
    assert [delay for delay, _, _ in plan.later] == [240]


def test_plan_delay_is_real_time_across_dst_change() -> None:
    # Clock change 2026-10-25 03:00 -> 02:00: between 01:30 CEST and 02:10 CET 1 h 40 min pass.
    now = datetime(2026, 10, 25, 1, 30, tzinfo=TZ)
    clock = FakeClock(now)
    start = datetime(2026, 10, 25, 2, 10, tzinfo=TZ, fold=1)
    event = CalendarEvent(
        id="e1",
        title="x",
        start=start,
        end=start + timedelta(hours=1),
        meet_url="https://meet.google.com/a",
        organizer=None,
        my_response=None,
        ongoing=False,
    )
    plan = plan_reminders([event], [5], set(), clock.now())
    assert [delay for delay, _, _ in plan.later] == [100 * 60 - 300]


class FakeTimer:
    def __init__(self, delay: float, callback: Callable[[], None]) -> None:
        self.delay = delay
        self.callback = callback
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True

    def fire(self) -> None:
        self.callback()


class FakeCallLater:
    def __init__(self) -> None:
        self.timers: list[FakeTimer] = []

    def __call__(self, delay: float, callback: Callable[[], None]) -> FakeTimer:
        timer = FakeTimer(delay, callback)
        self.timers.append(timer)
        return timer

    @property
    def active(self) -> list[FakeTimer]:
        return [t for t in self.timers if not t.cancelled]


def make_scheduler() -> tuple[ReminderScheduler, FakeClock, FakeCallLater, EventSubscription]:
    clock = FakeClock()
    bus = EventBus(clock)
    sub = bus.subscribe()
    later = FakeCallLater()
    return ReminderScheduler(clock, bus, [5, 1], later), clock, later, sub


async def drain(sub: EventSubscription) -> list[tuple[str, dict[str, object]]]:
    out: list[tuple[str, dict[str, object]]] = []
    while True:
        try:
            event = await asyncio.wait_for(sub.next(), 0.01)
        except TimeoutError:
            return out
        out.append((event.kind, event.data))


async def test_timer_emits_meeting_soon_with_real_starts_in() -> None:
    scheduler, clock, later, sub = make_scheduler()
    event = meeting(clock, 600)
    scheduler.update([event])
    assert [t.delay for t in later.active] == [300, 540]
    clock.advance(301)
    later.active[0].fire()
    assert await drain(sub) == [
        ("meeting.soon", {"event_id": "e1", "title": "Daily", "starts_in_s": 299})
    ]


async def test_timer_firing_after_start_emits_nothing() -> None:
    scheduler, clock, later, sub = make_scheduler()
    scheduler.update([meeting(clock, 600)])
    clock.advance(601)  # suspend: the wall clock moved further than the loop clock
    for timer in later.active:
        timer.fire()
    assert await drain(sub) == []


async def test_update_fires_past_threshold_immediately_and_not_twice() -> None:
    scheduler, clock, later, sub = make_scheduler()
    event = meeting(clock, 180)
    scheduler.update([event])
    scheduler.update([event])
    assert await drain(sub) == [
        ("meeting.soon", {"event_id": "e1", "title": "Daily", "starts_in_s": 180})
    ]
    assert [t.delay for t in later.active] == [120]


async def test_fired_timer_is_not_repeated_after_next_update() -> None:
    scheduler, clock, later, sub = make_scheduler()
    event = meeting(clock, 600)
    scheduler.update([event])
    clock.advance(300)
    later.active[0].fire()
    scheduler.update([event])
    assert len(await drain(sub)) == 1
    assert [t.delay for t in later.active] == [240]


async def test_update_cancels_previous_handles() -> None:
    scheduler, clock, later, _ = make_scheduler()
    scheduler.update([meeting(clock, 600)])
    first = list(later.timers)
    scheduler.update([meeting(clock, 600)])
    assert all(t.cancelled for t in first)
    assert len(later.active) == 2


async def test_close_cancels_and_blocks_updates() -> None:
    scheduler, clock, later, sub = make_scheduler()
    scheduler.update([meeting(clock, 600)])
    scheduler.close()
    assert later.active == []
    scheduler.update([meeting(clock, 180)])
    assert later.active == []
    assert await drain(sub) == []


async def test_callback_after_close_emits_nothing() -> None:
    scheduler, clock, later, sub = make_scheduler()
    scheduler.update([meeting(clock, 600)])
    timers = list(later.timers)
    scheduler.close()
    clock.advance(301)
    timers[0].fire()
    assert await drain(sub) == []


async def test_fired_set_is_pruned_to_last_read() -> None:
    scheduler, clock, _, sub = make_scheduler()
    event = meeting(clock, 180)
    scheduler.update([event])
    scheduler.update([])
    scheduler.update([event])  # disappeared from the read and came back: the sent memory is pruned
    assert len(await drain(sub)) == 2
