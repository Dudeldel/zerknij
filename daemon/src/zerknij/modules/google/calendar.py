"""Google Calendar (spec §7.8): the client, the `calendar` topic with meetings that have a Meet
link within the next 24 hours, and the `meeting.soon` reminders (spec §5.5) with event loop timers.

`plan_reminders` is a pure function: from the list of meetings, thresholds and the set of
already sent pairs it computes what to send right away and what to schedule. `ReminderScheduler`
holds the set of sent pairs (in memory only) and the timers, and after every calendar read
plans everything anew.
"""

from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, Literal

import httpx
import structlog
from pydantic import BaseModel

from zerknij.core.clock import TZ, Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus
from zerknij.core.preview import preview
from zerknij.core.supervisor import PollingSource
from zerknij.core.timers import CallLater, TimerHandle, loop_call_later
from zerknij.core.topics import ErrorKind
from zerknij.modules.google.account import GoogleAccount
from zerknij.modules.google.auth import SCOPE_CALENDAR
from zerknij.modules.google.config import CalendarConfig
from zerknij.modules.google.http import google_json

log = structlog.get_logger(__name__)

EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
SERVICE = "Google Calendar"
# We do not fetch further pages: the first 50 by start time cover the nearest meetings.
MAX_RESULTS = 50


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class CalendarClient:
    def __init__(self, http: httpx.AsyncClient, account: GoogleAccount) -> None:
        self._http = http
        self._account = account

    async def events(self, time_min: datetime, time_max: datetime) -> dict[str, Any]:
        params: dict[str, str | int] = {
            "timeMin": _utc(time_min),
            "timeMax": _utc(time_max),
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": MAX_RESULTS,
        }
        body = await google_json(
            self._http,
            self._account,
            EVENTS_URL,
            service=SERVICE,
            scopes=(SCOPE_CALENDAR,),
            params=params,
        )
        if not isinstance(body, dict):
            raise SourceFailure(
                ErrorKind.INTERNAL,
                f"{SERVICE}: nieoczekiwany kształt odpowiedzi ({type(body).__name__})",
            )
        return body


LOOKBACK = timedelta(hours=1)
LOOKAHEAD = timedelta(hours=24)
SOON_S = 30 * 60
INTERVAL_SOON_S = 60
INTERVAL_IDLE_S = 300
NO_TITLE = "(bez tytułu)"

RESPONSES: dict[str, Literal["accepted", "tentative", "needs_action"]] = {
    "accepted": "accepted",
    "tentative": "tentative",
    "needsAction": "needs_action",
}


class CalendarEvent(BaseModel):
    id: str
    title: str
    start: datetime
    end: datetime
    meet_url: str
    organizer: str | None
    my_response: Literal["accepted", "tentative", "needs_action"] | None
    ongoing: bool


class CalendarData(BaseModel):
    events: list[CalendarEvent]
    next_id: str | None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _meet_url(item: Mapping[str, Any]) -> str | None:
    link = _text(item.get("hangoutLink"))
    if link is not None:
        return link
    conference = item.get("conferenceData")
    entry_points = conference.get("entryPoints") if isinstance(conference, Mapping) else None
    if not isinstance(entry_points, list):
        return None
    for entry in entry_points:
        if isinstance(entry, Mapping) and entry.get("entryPointType") == "video":
            uri = _text(entry.get("uri"))
            if uri is not None:
                return uri
    return None


def _moment(value: object) -> datetime:
    """A timezone-aware time as a moment in `Europe/Warsaw`; a missing timezone is an error."""
    if not isinstance(value, str):
        raise TypeError("dateTime nie jest tekstem")
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("dateTime bez strefy")
    return moment.astimezone(TZ)


def _self_attendee(item: Mapping[str, Any]) -> Mapping[str, Any] | None:
    attendees = item.get("attendees")
    if not isinstance(attendees, list):
        return None
    for attendee in attendees:
        if isinstance(attendee, Mapping) and attendee.get("self") is True:
            return attendee
    return None


def _my_response(
    item: Mapping[str, Any], me: Mapping[str, Any] | None
) -> Literal["accepted", "tentative", "needs_action"] | None:
    if me is not None:
        status = me.get("responseStatus")
        return RESPONSES.get(status) if isinstance(status, str) else None
    organizer = item.get("organizer")
    if isinstance(organizer, Mapping) and organizer.get("self"):
        return "accepted"
    return None


def _organizer(item: Mapping[str, Any]) -> str | None:
    organizer = item.get("organizer")
    if not isinstance(organizer, Mapping):
        return None
    return _text(organizer.get("displayName")) or _text(organizer.get("email"))


def _parse_item(item: Mapping[str, Any], now: datetime) -> CalendarEvent | None:
    """`None` when the event is dropped by the filter; an exception when it has a bad shape."""
    if item.get("status") == "cancelled":
        return None
    start_raw = item.get("start")
    end_raw = item.get("end")
    if not isinstance(start_raw, Mapping) or "dateTime" not in start_raw:
        return None  # all-day
    meet_url = _meet_url(item)
    if meet_url is None:
        return None
    me = _self_attendee(item)
    if me is not None and me.get("responseStatus") == "declined":
        return None
    event_id = _text(item.get("id"))
    if event_id is None:
        raise ValueError("brak id")
    if not isinstance(end_raw, Mapping):
        raise TypeError("brak end")
    start = _moment(start_raw["dateTime"])
    end = _moment(end_raw["dateTime"])
    now_ts = now.timestamp()
    if end.timestamp() <= now_ts:
        return None
    summary = item.get("summary")
    title = preview(summary) if isinstance(summary, str) else ""
    return CalendarEvent(
        id=event_id,
        title=title or NO_TITLE,
        start=start,
        end=end,
        meet_url=meet_url,
        organizer=_organizer(item),
        my_response=_my_response(item, me),
        ongoing=start.timestamp() <= now_ts,
    )


def parse_events(raw: dict[str, Any], now: datetime) -> list[CalendarEvent]:
    """Meetings with a Meet link after filtering, in response order, without trimming."""
    items = raw.get("items", []) if isinstance(raw, Mapping) else None
    if not isinstance(items, list):
        shape = type(items).__name__ if isinstance(raw, Mapping) else type(raw).__name__
        raise SourceFailure(
            ErrorKind.INTERNAL, f"{SERVICE}: nieoczekiwany kształt odpowiedzi ({shape})"
        )
    events: list[CalendarEvent] = []
    for index, item in enumerate(items):
        try:
            if not isinstance(item, Mapping):
                raise TypeError("wydarzenie nie jest obiektem")
            event = _parse_item(item, now)
        except (KeyError, TypeError, ValueError) as exc:
            # Only the index and the exception class: the message could contain response content.
            log.warning("calendar_item_skipped", index=index, error=type(exc).__name__)
            continue
        if event is not None:
            events.append(event)
    return events


# (event id, ISO `start`, threshold in minutes): a rescheduled meeting gets new keys.
ReminderKey = tuple[str, str, int]


@dataclass
class ReminderPlan:
    # To send now: at most one reminder per meeting.
    fire_now: list[tuple[ReminderKey, CalendarEvent]] = field(default_factory=list)
    # (delay in seconds, key, meeting) for thresholds that have not passed yet.
    later: list[tuple[float, ReminderKey, CalendarEvent]] = field(default_factory=list)
    # All passed thresholds that must be marked as sent (also those without an event).
    mark: set[ReminderKey] = field(default_factory=set)


def plan_reminders(
    events: Sequence[CalendarEvent],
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

    def update(self, meetings: Sequence[CalendarEvent]) -> None:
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

    def _on_timer(self, key: ReminderKey, event: CalendarEvent) -> None:
        if self._closed or key in self._fired:
            return
        self._fired.add(key)
        # The loop timer does not count sleep time, so after wake-up it may fire after the meeting
        # start. Then we send nothing; the refresh after wake-up recomputes the plan.
        self._emit(key, event)

    def _emit(self, key: ReminderKey, event: CalendarEvent) -> None:
        remaining = event.start.timestamp() - self._clock.now().timestamp()
        if remaining <= 0:
            return
        log.info("meeting_soon", event_id=event.id, threshold_min=key[2])
        self._events.emit(
            "meeting.soon",
            {"event_id": event.id, "title": event.title, "starts_in_s": round(remaining)},
        )


class CalendarSource(PollingSource):
    topic = "calendar"

    def __init__(
        self,
        client: CalendarClient,
        config: CalendarConfig,
        clock: Clock,
        *,
        events: EventBus,
        max_items: int,
        call_later: CallLater | None = None,
    ) -> None:
        self._client = client
        self._clock = clock
        self._max_items = max_items
        self._reminders = ReminderScheduler(clock, events, config.remind_minutes, call_later)
        self._last: CalendarData | None = None

    async def poll(self) -> CalendarData:
        now = self._clock.now()
        raw = await self._client.events(now - LOOKBACK, now + LOOKAHEAD)
        meetings = parse_events(raw, now)
        self._reminders.update(meetings)
        events = sorted(meetings, key=lambda event: event.start.timestamp())[: self._max_items]
        now_ts = now.timestamp()
        # An ongoing meeting also counts as "next" (user decision 2026-10-06).
        next_id = next((e.id for e in events if e.end.timestamp() > now_ts), None)
        self._last = CalendarData(events=events, next_id=next_id)
        return self._last

    def interval(self) -> float:
        if self._last is None:
            return INTERVAL_IDLE_S
        now_ts = self._clock.now().timestamp()
        for event in self._last.events:
            # Ongoing or starting within 30 min (computed at call time, not at read time).
            if event.end.timestamp() > now_ts and event.start.timestamp() - now_ts <= SOON_S:
                return INTERVAL_SOON_S
        return INTERVAL_IDLE_S

    def close(self) -> None:
        self._reminders.close()
