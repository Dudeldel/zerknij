"""Przypomnienia `meeting.soon` (spec §5.5, §7.8) z timerami pętli zdarzeń.

`plan_reminders` jest czystą funkcją: z listy spotkań, progów i zbioru już wysłanych par liczy,
co wysłać od razu i co zaplanować. `ReminderScheduler` trzyma zbiór wysłanych par (tylko w
pamięci) i timery, a po każdym odczycie kalendarza planuje wszystko od nowa.
"""

import asyncio
from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Protocol

import structlog

from deskstation.core.clock import Clock
from deskstation.core.events import EventBus

if TYPE_CHECKING:
    from deskstation.sources.calendar import CalendarEvent

log = structlog.get_logger(__name__)

# (id wydarzenia, `start` w ISO, próg w minutach): przeniesione spotkanie to nowe klucze.
ReminderKey = tuple[str, str, int]


class TimerHandle(Protocol):
    def cancel(self) -> None: ...


CallLater = Callable[[float, Callable[[], None]], TimerHandle]


def loop_call_later(delay: float, callback: Callable[[], None]) -> TimerHandle:
    return asyncio.get_running_loop().call_later(delay, callback)


@dataclass
class ReminderPlan:
    # Do wysłania teraz: najwyżej jedno przypomnienie na spotkanie.
    fire_now: "list[tuple[ReminderKey, CalendarEvent]]" = field(default_factory=list)
    # (opóźnienie w sekundach, klucz, spotkanie) dla progów, które jeszcze nie minęły.
    later: "list[tuple[float, ReminderKey, CalendarEvent]]" = field(default_factory=list)
    # Wszystkie minione progi, które trzeba oznaczyć jako wysłane (także te bez zdarzenia).
    mark: set[ReminderKey] = field(default_factory=set)


def plan_reminders(
    events: "Sequence[CalendarEvent]",
    remind_minutes: Sequence[int],
    fired: AbstractSet[ReminderKey],
    now: datetime,
) -> ReminderPlan:
    """Plan przypomnień (decyzja 7).

    Dla spotkania, które jeszcze się nie zaczęło, z minionych i niewysłanych progów wysyłamy
    jedno przypomnienie, dla najbliższego początku. Progi przyszłe dostają opóźnienie.
    Odstępy liczymy na znacznikach czasu, bo różnica dwóch czasów z tą samą strefą ignoruje
    zmianę czasu.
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
            plan.fire_now.append((past[-1], event))  # progi malejąco: ostatni jest najbliższy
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
        """Anuluje dotychczasowe timery i planuje od nowa na podstawie ostatniego odczytu."""
        if self._closed:
            return
        self._cancel_timers()
        # Pamięć wysłanych par tylko dla spotkań z ostatniego odczytu.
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
        # Timer pętli nie liczy czasu uśpienia, więc po wybudzeniu może odpalić po początku
        # spotkania. Wtedy nic nie wysyłamy; odświeżenie po wybudzeniu przelicza plan.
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
