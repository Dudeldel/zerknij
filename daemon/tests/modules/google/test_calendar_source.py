import asyncio
import json
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest

from tests.helpers.clock import FakeClock
from zerknij.catalog import full_catalog
from zerknij.core.clock import TZ
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus
from zerknij.core.privacy import PrivacyGate
from zerknij.core.topics import ErrorKind, TopicState, TopicStatus
from zerknij.modules.google.calendar import CalendarSource, parse_events
from zerknij.modules.google.config import CalendarConfig

NOW = datetime(2026, 9, 29, 10, 20, 6, tzinfo=TZ)
MEET = "https://meet.google.com/aaa-bbbb-ccc"


def at(delta_min: float) -> dict[str, str]:
    return {
        "dateTime": (NOW + timedelta(minutes=delta_min)).isoformat(),
        "timeZone": "Europe/Warsaw",
    }


def item(id: str, start_min: float, end_min: float, **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "kind": "calendar#event",
        "id": id,
        "status": "confirmed",
        "summary": f"Spotkanie {id}",
        "hangoutLink": MEET,
        "start": at(start_min),
        "end": at(end_min),
        "organizer": {"email": "boss@example.com", "displayName": "Szef"},
        "attendees": [
            {"email": "boss@example.com", "organizer": True, "responseStatus": "accepted"},
            {"email": "a@example.com", "self": True, "responseStatus": "accepted"},
        ],
    }
    base.update(extra)
    return base


def parse(*items: dict[str, Any]) -> list[Any]:
    return parse_events({"kind": "calendar#events", "items": list(items)}, NOW)


def ids(events: list[Any]) -> list[str]:
    return [event.id for event in events]


def test_keeps_hangout_link_event() -> None:
    [event] = parse(item("a", 30, 60))
    assert event.id == "a"
    assert event.title == "Spotkanie a"
    assert event.meet_url == MEET
    assert event.start == NOW + timedelta(minutes=30)
    assert event.end == NOW + timedelta(minutes=60)
    assert event.start.utcoffset() == timedelta(hours=2)
    assert event.organizer == "Szef"
    assert event.my_response == "accepted"
    assert event.ongoing is False


def test_keeps_event_with_only_conference_data_video() -> None:
    raw = item("a", 30, 60)
    del raw["hangoutLink"]
    raw["conferenceData"] = {
        "entryPoints": [
            {"entryPointType": "phone", "uri": "tel:+48123"},
            {"entryPointType": "video", "uri": MEET},
        ]
    }
    [event] = parse(raw)
    assert event.meet_url == MEET


@pytest.mark.parametrize(
    "conference",
    [
        {"entryPoints": [{"entryPointType": "phone", "uri": "tel:+48123"}]},
        {"entryPoints": [{"entryPointType": "video"}]},
        {"entryPoints": [{"entryPointType": "video", "uri": ""}]},
        {"entryPoints": "x"},
        {},
    ],
)
def test_drops_event_without_video_link(conference: dict[str, Any]) -> None:
    raw = item("a", 30, 60)
    del raw["hangoutLink"]
    raw["conferenceData"] = conference
    assert parse(raw) == []


def test_empty_hangout_link_falls_back_to_conference_data() -> None:
    raw = item("a", 30, 60, hangoutLink="")
    assert parse(raw) == []
    raw["conferenceData"] = {"entryPoints": [{"entryPointType": "video", "uri": MEET}]}
    assert parse(raw)[0].meet_url == MEET


def test_tentative_and_ongoing_are_kept() -> None:
    tentative = item("t", 30, 60)
    tentative["attendees"][1]["responseStatus"] = "tentative"
    needs = item("n", 40, 60)
    needs["attendees"][1]["responseStatus"] = "needsAction"
    running = item("r", -10, 20)
    events = parse(tentative, needs, running)
    assert [(e.id, e.my_response, e.ongoing) for e in events] == [
        ("t", "tentative", False),
        ("n", "needs_action", False),
        ("r", "accepted", True),
    ]


def test_drops_cancelled_all_day_declined_and_ended() -> None:
    declined = item("d", 30, 60)
    declined["attendees"][1]["responseStatus"] = "declined"
    all_day = item("ad", 0, 0)
    all_day["start"] = {"date": "2026-09-29"}
    all_day["end"] = {"date": "2026-09-30"}
    events = parse(
        item("ok", 30, 60),
        item("c", 30, 60, status="cancelled"),
        all_day,
        declined,
        item("ended", -60, -1),
        item("ends_now", -60, 0),
    )
    assert ids(events) == ["ok"]


def test_declined_by_someone_else_is_kept() -> None:
    raw = item("a", 30, 60)
    raw["attendees"][0]["responseStatus"] = "declined"
    assert ids(parse(raw)) == ["a"]


def test_title_and_organizer_fallbacks() -> None:
    raw = item("a", 30, 60, organizer={"email": "boss@example.com"})
    del raw["summary"]
    [event] = parse(raw)
    assert event.title == "(bez tytułu)"
    assert event.organizer == "boss@example.com"
    raw = item("b", 30, 60, summary="  \n ")
    del raw["organizer"]
    [event] = parse(raw)
    assert event.title == "(bez tytułu)"
    assert event.organizer is None


def test_long_title_is_cut_to_preview() -> None:
    [event] = parse(item("a", 30, 60, summary="x" * 500))
    assert len(event.title) == 140


def test_own_event_without_attendees_is_accepted() -> None:
    raw = item("a", 30, 60, organizer={"email": "a@example.com", "self": True})
    del raw["attendees"]
    assert parse(raw)[0].my_response == "accepted"
    raw = item("b", 30, 60)
    del raw["attendees"]
    assert parse(raw)[0].my_response is None


def test_foreign_offset_is_converted_to_warsaw() -> None:
    raw = item("a", 0, 0)
    raw["start"] = {"dateTime": "2026-09-29T06:00:00-04:00"}  # 12:00 Warsaw
    raw["end"] = {"dateTime": "2026-09-29T07:00:00-04:00"}
    [event] = parse(raw)
    assert event.start == datetime(2026, 9, 29, 12, 0, tzinfo=TZ)
    assert event.start.utcoffset() == timedelta(hours=2)
    assert event.end.isoformat() == "2026-09-29T13:00:00+02:00"


def test_utc_z_suffix_is_accepted() -> None:
    raw = item("a", 0, 0)
    raw["start"] = {"dateTime": "2026-09-29T10:00:00Z"}
    raw["end"] = {"dateTime": "2026-09-29T11:00:00Z"}
    assert parse(raw)[0].start.isoformat() == "2026-09-29T12:00:00+02:00"


def test_skips_malformed_items(capsys: pytest.CaptureFixture[str]) -> None:
    no_id = item("a", 30, 60)
    del no_id["id"]
    bad_date = item("b", 30, 60)
    bad_date["start"] = {"dateTime": "SEKRET-nie-data"}
    naive = item("c", 30, 60)
    naive["start"] = {"dateTime": "2026-09-29T11:00:00"}
    events = parse(no_id, bad_date, naive, "SEKRET-nie-obiekt", item("ok", 30, 60))  # type: ignore[arg-type]
    assert ids(events) == ["ok"]
    assert "SEKRET" not in capsys.readouterr().out


def test_missing_items_is_empty() -> None:
    assert parse_events({"kind": "calendar#events"}, NOW) == []


@pytest.mark.parametrize("raw", [[], "x", {"items": "SEKRET"}, {"items": {"a": 1}}])
def test_unexpected_shape_is_internal_failure(raw: Any) -> None:
    with pytest.raises(SourceFailure) as info:
        parse_events(raw, NOW)
    assert info.value.kind is ErrorKind.INTERNAL
    assert info.value.message.startswith("Google Calendar: nieoczekiwany kształt odpowiedzi (")
    assert "SEKRET" not in info.value.message


class FakeClient:
    def __init__(self, raw: dict[str, Any] | Exception) -> None:
        self.raw = raw
        self.calls: list[tuple[datetime, datetime]] = []

    async def events(self, time_min: datetime, time_max: datetime) -> dict[str, Any]:
        self.calls.append((time_min, time_max))
        if isinstance(self.raw, Exception):
            raise self.raw
        return self.raw


class FakeTimer:
    def __init__(self, delay: float, callback: Callable[[], None]) -> None:
        self.delay = delay
        self.callback = callback
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class FakeCallLater:
    def __init__(self) -> None:
        self.timers: list[FakeTimer] = []

    def __call__(self, delay: float, callback: Callable[[], None]) -> FakeTimer:
        self.timers.append(timer := FakeTimer(delay, callback))
        return timer


def make_source(
    raw: dict[str, Any] | Exception,
    *,
    max_items: int = 20,
    remind: list[int] | None = None,
) -> tuple[CalendarSource, FakeClient, FakeClock, FakeCallLater, EventBus]:
    clock = FakeClock(NOW)
    client = FakeClient(raw)
    later = FakeCallLater()
    bus = EventBus(clock)
    config = CalendarConfig(remind_minutes=remind or [5, 1])
    source = CalendarSource(
        client,  # type: ignore[arg-type]
        config,
        clock,
        events=bus,
        max_items=max_items,
        call_later=later,
    )
    return source, client, clock, later, bus


def response(*items: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "calendar#events", "items": list(items)}


async def test_poll_returns_sorted_trimmed_data_and_next_id() -> None:
    raw = response(*[item(f"e{i:02d}", 10 + i, 20 + i) for i in range(24, -1, -1)])
    source, client, _, _, _ = make_source(raw, max_items=20)
    data = await source.poll()
    assert [e.id for e in data.events] == [f"e{i:02d}" for i in range(20)]  # type: ignore[attr-defined]
    assert data.next_id == "e00"  # type: ignore[attr-defined]
    assert client.calls == [(NOW - timedelta(hours=1), NOW + timedelta(hours=24))]


async def test_sort_is_stable_for_equal_starts() -> None:
    source, *_ = make_source(response(item("b", 30, 60), item("a", 30, 60), item("c", 10, 20)))
    data = await source.poll()
    assert [e.id for e in data.events] == ["c", "b", "a"]  # type: ignore[attr-defined]


async def test_next_id_prefers_ongoing() -> None:
    # User decision 2026-10-06: an ongoing meeting counts as the "next meeting".
    source, *_ = make_source(response(item("run", -10, 20), item("next", 30, 60)))
    data = await source.poll()
    assert data.next_id == "run"  # type: ignore[attr-defined]


async def test_only_ongoing_is_next() -> None:
    source, *_ = make_source(response(item("run", -10, 20)))
    data = await source.poll()
    assert data.next_id == "run"  # type: ignore[attr-defined]


async def test_ended_event_is_not_next() -> None:
    source, *_ = make_source(response(item("done", -50, -10), item("next", 30, 60)))
    data = await source.poll()
    assert data.next_id == "next"  # type: ignore[attr-defined]


async def test_event_ending_now_is_not_next() -> None:
    source, *_ = make_source(response(item("done", -30, 0), item("next", 30, 60)))
    data = await source.poll()
    assert data.next_id == "next"  # type: ignore[attr-defined]


async def test_only_ended_has_no_next_id() -> None:
    source, *_ = make_source(response(item("done", -50, -10)))
    data = await source.poll()
    assert data.next_id is None  # type: ignore[attr-defined]


async def test_next_id_is_taken_from_trimmed_list() -> None:
    raw = response(item("next", 30, 60), item("run2", -5, 20), item("run1", -10, 20))
    source, *_ = make_source(raw, max_items=2)
    data = await source.poll()
    assert [e.id for e in data.events] == ["run1", "run2"]  # type: ignore[attr-defined]
    assert data.next_id == "run1"  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("start_min", "end_min", "expected"),
    [(30, 60, 60), (31, 60, 300), (-10, 20, 60), (None, None, 300)],
)
async def test_interval(start_min: int | None, end_min: int | None, expected: int) -> None:
    items = [] if start_min is None or end_min is None else [item("a", start_min, end_min)]
    source, *_ = make_source(response(*items))
    assert source.interval() == 300  # before the first read
    await source.poll()
    assert source.interval() == expected


async def test_interval_is_recomputed_at_call_time() -> None:
    source, _, clock, *_ = make_source(response(item("a", 40, 60)))
    await source.poll()
    assert source.interval() == 300
    clock.advance(11 * 60)
    assert source.interval() == 60
    clock.advance(50 * 60)  # after it ends
    assert source.interval() == 300


async def test_poll_schedules_reminders_from_full_list() -> None:
    source, _, _, later, _ = make_source(
        response(*[item(f"e{i}", 10 + i, 30 + i) for i in range(3)]), max_items=1
    )
    await source.poll()
    assert sorted(t.delay for t in later.timers) == [300, 360, 420, 540, 600, 660]


async def test_repeated_polls_in_reminder_window_give_one_event() -> None:
    source, _, _, _, bus = make_source(response(item("a", 3, 30)))
    sub = bus.subscribe()
    await source.poll()
    await source.poll()
    await source.poll()
    event = await asyncio.wait_for(sub.next(), 0.1)
    assert event.kind == "meeting.soon"
    assert event.data == {"event_id": "a", "title": "Spotkanie a", "starts_in_s": 180}
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(sub.next(), 0.01)


async def test_failed_poll_keeps_timers_and_propagates() -> None:
    source, client, _, later, _ = make_source(response(item("a", 10, 30)))
    await source.poll()
    client.raw = SourceFailure(ErrorKind.NETWORK, "x")
    with pytest.raises(SourceFailure):
        await source.poll()
    assert all(not t.cancelled for t in later.timers[-2:])


async def test_close_cancels_timers() -> None:
    source, _, _, later, _ = make_source(response(item("a", 10, 30)))
    await source.poll()
    source.close()
    assert all(t.cancelled for t in later.timers)
    await source.poll()
    assert all(t.cancelled for t in later.timers)


async def test_calendar_does_not_emit_new_item() -> None:
    source, _, _, _, bus = make_source(response(item("a", 100, 130)))
    sub = bus.subscribe()
    await source.poll()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(sub.next(), 0.01)


async def test_meeting_soon_is_redacted_to_starts_in_s_when_locked() -> None:
    source, _, _, _, bus = make_source(response(item("a", 3, 30)))
    sub = bus.subscribe()
    await source.poll()
    event = await asyncio.wait_for(sub.next(), 0.1)
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_event(
        event, active=False
    )
    assert projected.data == {"starts_in_s": 180}


async def test_topic_is_redacted_to_count_when_locked() -> None:
    source, *_ = make_source(response(item("a", 30, 60), item("b", 40, 60)))
    data = await source.poll()
    state = TopicState(status=TopicStatus.OK, updated_at=NOW, data=data.model_dump(mode="json"))
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_topic(
        "calendar", state, active=False
    )
    assert projected.status is TopicStatus.REDACTED
    assert projected.data == {"count": 2}
    dumped = json.dumps(projected.model_dump(mode="json"))
    assert "Spotkanie" not in dumped
    assert "meet.google.com" not in dumped
    assert "Szef" not in dumped
