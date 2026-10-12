"""`meeting.soon` reminders (spec §5.5, §7.8) with event loop timers.

`plan_reminders` is a pure function: from the list of meetings, thresholds and the set of
already sent pairs it computes what to send right away and what to schedule. `ReminderScheduler`
holds the set of sent pairs (in memory only) and the timers, and after every calendar read
plans everything anew.
"""

import asyncio
from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Protocol

import structlog

from zerknij.core.clock import Clock
from zerknij.core.events import EventBus

if TYPE_CHECKING:
    from zerknij.sources.calendar import CalendarEvent

log = structlog.get_logger(__name__)

# (event id, ISO `start`, threshold in minutes): a rescheduled meeting gets new keys.
ReminderKey = tuple[str, str, int]


class TimerHandle(Protocol):
    def cancel(self) -> None: ...


CallLater = Callable[[float, Callable[[], None]], TimerHandle]


def loop_call_later(delay: float, callback: Callable[[], None]) -> TimerHandle:
    return asyncio.get_running_loop().call_later(delay, callback)


@dataclass
class ReminderPlan:
    # To send now: at most one reminder per meeting.
    fire_now: "list[tuple[ReminderKey, CalendarEvent]]" = field(default_factory=list)
    # (delay in seconds, key, meeting) for thresholds that have not passed yet.
    later: "list[tuple[float, ReminderKey, CalendarEvent]]" = field(default_factory=list)
    # All passed thresholds that must be marked as sent (also those without an event).
    mark: set[ReminderKey] = field(default_factory=set)


def plan_reminders(
    events: "Sequence[CalendarEvent]",
    remind_minutes: Sequence[int],
    fired: AbstractSet[ReminderKey],
    now: datetime,
) -> ReminderPlan:
    """Reminder plan (decision 7).

    For a meeting that has not started yet, from the passed and unsent thresholds we send one
    reminder, for the nearest start. Future thresholds get a delay.
    We compute intervals on timestamps, because the difference of two times with the same
    timezone ignores daylight saving changes.
    """
    plan = ReminderPlan()
    now_ts = now.timestamp()
    for event in events:
        start_ts = event.start.timestamp()
        if start_ts <= now_ts:
            continue
        start_iso = event.start.isoformat()
        past: list[ReminderKey] = []
        for minutes in sorted(set(remind_minutes), reverse=True):
            key = (event.id, start_iso, minutes)
            if key in fired:
                continue
            delay = start_ts - minutes * 60 - now_ts
            if delay <= 0:
                past.append(key)
            else:
                plan.later.append((delay, key, event))
        if past:
            plan.mark.update(past)
            # thresholds descending: the last one is the nearest
            plan.fire_now.append((past[-1], event))
    return plan


class ReminderScheduler:
    def __init__(
        self,
        clock: Clock,
        events: EventBus,
        remind_minutes: Sequence[int],
        call_later: CallLater | None = None,
    ) -> None:
        self._clock = clock
        self._events = events
        self._remind_minutes = tuple(remind_minutes)
        self._call_later = call_later if call_later is not None else loop_call_later
        self._fired: set[ReminderKey] = set()
        self._handles: list[TimerHandle] = []
        self._closed = False

    def update(self, meetings: "Sequence[CalendarEvent]") -> None:
        """Cancels the existing timers and plans anew from the last read."""
        if self._closed:
            return
        self._cancel_timers()
        # Memory of sent pairs only for meetings from the last read.
        present = {(event.id, event.start.isoformat()) for event in meetings}
        self._fired = {key for key in self._fired if key[:2] in present}
        plan = plan_reminders(meetings, self._remind_minutes, self._fired, self._clock.now())
        self._fired |= plan.mark
        for key, event in plan.fire_now:
            self._emit(key, event)
        for delay, key, event in plan.later:
            self._handles.append(self._call_later(delay, partial(self._on_timer, key, event)))

    def close(self) -> None:
        self._closed = True
        self._cancel_timers()

    def _cancel_timers(self) -> None:
        handles, self._handles = self._handles, []
        for handle in handles:
            handle.cancel()

    def _on_timer(self, key: ReminderKey, event: "CalendarEvent") -> None:
        if self._closed or key in self._fired:
            return
        self._fired.add(key)
        # The loop timer does not count sleep time, so after wake-up it may fire after the meeting
        # start. Then we send nothing; the refresh after wake-up recomputes the plan.
        self._emit(key, event)

    def _emit(self, key: ReminderKey, event: "CalendarEvent") -> None:
        remaining = event.start.timestamp() - self._clock.now().timestamp()
        if remaining <= 0:
            return
        log.info("meeting_soon", event_id=event.id, threshold_min=key[2])
        self._events.emit(
            "meeting.soon",
            {"event_id": event.id, "title": event.title, "starts_in_s": round(remaining)},
        )
