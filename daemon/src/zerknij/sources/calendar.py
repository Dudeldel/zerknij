"""`calendar` topic (spec §7.8): meetings with a Meet link within the next 24 hours."""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Literal

import structlog
from pydantic import BaseModel

from zerknij.config import CalendarConfig
from zerknij.core.clock import TZ, Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus
from zerknij.core.preview import preview
from zerknij.core.supervisor import PollingSource
from zerknij.core.timers import CallLater
from zerknij.core.topics import ErrorKind
from zerknij.integrations.google_calendar import SERVICE, CalendarClient
from zerknij.sources.reminders import ReminderScheduler

log = structlog.get_logger(__name__)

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
