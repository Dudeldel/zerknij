"""Topic `messengers` (spec §7.10): counter from tab titles, `new_item` rule and source (M4)."""

import asyncio
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from structlog.testing import capture_logs

from tests.helpers.clock import FakeClock
from tests.helpers.extension import connect_extension
from tests.helpers.wait import wait_until
from zerknij.api.auth import auth_middleware
from zerknij.core.db import Database
from zerknij.core.events import Event, EventBus, EventSubscription
from zerknij.core.store import StateStore
from zerknij.core.supervisor import Supervisor
from zerknij.core.topics import TopicStatus
from zerknij.modules.browser import messengers
from zerknij.modules.browser.config import BrowserConfig, BrowserWatch
from zerknij.modules.browser.hub import BrowserHub, ExtTab
from zerknij.modules.browser.messengers import (
    NOT_CONNECTED,
    TOPIC,
    DisplayUnread,
    MessengersSource,
    UnreadTracker,
    build_messengers,
    initial_reference,
    unread_from_title,
)

DEFAULT = re.compile(r"\((\d+)\)")
FB = "https://www.facebook.com/messages/e2ee/t/1"
WA = "https://web.whatsapp.com/"
TOKEN = "t" * 40
SECRET = "SEKRET"


def tab(url: str, title: str, tab_id: int = 1) -> ExtTab:
    return ExtTab(id=tab_id, window_id=1, url=url, title=title, active=False, group_id=-1)


# --- unread_from_title ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("(3) Messenger", 3),
        ("(1) Messenger | Facebook", 1),
        ("Messenger", None),
        ("(99+) WhatsApp", None),
        ("(123456) X", None),
        ("Imię 💖 Nazwisko(a)", None),
        ("(٣) X", None),  # non-ASCII digits
    ],
)
def test_unread_from_title_default(title: str, expected: int | None) -> None:
    assert unread_from_title(title, DEFAULT) == expected


def test_unread_from_title_custom_pattern() -> None:
    assert unread_from_title("(99+) X", re.compile(r"^\((\d+)\+?\)")) == 99


def test_unread_from_title_pattern_without_digits_in_group() -> None:
    assert unread_from_title("(ab) X", re.compile(r"\((\w+)\)")) is None


# --- build_messengers -------------------------------------------------------------------------


def test_build_takes_max_over_tabs() -> None:
    data = build_messengers(
        [tab(FB, "(3) Messenger"), tab(FB, "(5) Messenger", 2)], BrowserWatch(), DEFAULT
    )
    assert data.model_dump() == {
        "messenger": {"unread": 5, "open": True},
        "whatsapp": {"unread": 0, "open": False},
    }


def test_build_tab_without_number_is_open_with_zero() -> None:
    data = build_messengers([tab(FB, "Messenger | Facebook")], BrowserWatch(), DEFAULT)
    assert data.messenger.model_dump() == {"unread": 0, "open": True}


def test_build_no_tabs() -> None:
    assert build_messengers([], BrowserWatch(), DEFAULT).model_dump() == {
        "messenger": {"unread": 0, "open": False},
        "whatsapp": {"unread": 0, "open": False},
    }


def test_build_ignores_unwatched_tab() -> None:
    data = build_messengers([tab("https://example.com/", "(7) X")], BrowserWatch(), DEFAULT)
    assert data.messenger.unread == 0 and not data.messenger.open
    assert data.whatsapp.unread == 0 and not data.whatsapp.open


def test_build_whatsapp() -> None:
    data = build_messengers([tab(WA, "(2) WhatsApp")], BrowserWatch(), DEFAULT)
    assert data.whatsapp.model_dump() == {"unread": 2, "open": True}


# --- UnreadTracker ----------------------------------------------------------------------------


def events_of(tracker: UnreadTracker, steps: list[tuple[int, float]]) -> list[float]:
    return [t for unread, t in steps if tracker.observe(unread, open=True, now=t)]


def test_first_observation_warms_up() -> None:
    tracker = UnreadTracker(None, settle_s=30)
    assert events_of(tracker, [(0, 0), (3, 5)]) == []
    assert events_of(tracker, [(4, 50)]) == [50]


def test_first_observation_without_number() -> None:
    tracker = UnreadTracker(None, settle_s=30)
    assert events_of(tracker, [(0, 0), (1, 100)]) == [100]


def test_reload_with_initial() -> None:
    tracker = UnreadTracker(3, settle_s=30)
    assert events_of(tracker, [(0, 0), (3, 4)]) == []
    assert events_of(tracker, [(4, 200)]) == [200]


def test_read_then_new_message() -> None:
    tracker = UnreadTracker(3, settle_s=30)
    assert events_of(tracker, [(0, 0), (1, 60)]) == [60]


def test_new_message_right_after_reading_is_the_known_limit() -> None:
    tracker = UnreadTracker(3, settle_s=30)
    assert events_of(tracker, [(0, 0), (1, 10)]) == []
    assert events_of(tracker, [(2, 100)]) == [100]


def test_blinking_title() -> None:
    tracker = UnreadTracker(3, settle_s=30)
    steps: list[tuple[int, float]] = []
    t = 0.0
    while t < 120:
        steps += [(0, t), (3, t + 1.5)]
        t += 3
    assert events_of(tracker, steps) == []
    assert events_of(tracker, [(4, 130)]) == [130]


def test_close_and_reopen() -> None:
    tracker = UnreadTracker(3, settle_s=30)
    assert tracker.observe(0, open=False, now=0) is False
    assert events_of(tracker, [(0, 100), (3, 103)]) == []
    assert events_of(tracker, [(5, 110)]) == [110]


def test_progressive_loading() -> None:
    tracker = UnreadTracker(5, settle_s=30)
    assert events_of(tracker, [(0, 0), (2, 2), (5, 4)]) == []


def test_pause_during_drop_keeps_reference() -> None:
    tracker = UnreadTracker(3, settle_s=30)
    assert events_of(tracker, [(0, 0)]) == []
    tracker.pause()
    assert tracker.reference == 3
    assert events_of(tracker, [(3, 100)]) == []


def test_closed_tab_before_any_observation_keeps_reference_none() -> None:
    tracker = UnreadTracker(None, settle_s=30)
    assert tracker.observe(0, open=False, now=0) is False
    assert tracker.reference is None
    assert events_of(tracker, [(2, 100), (3, 110)]) == []  # warm-up from the first tab
    assert events_of(tracker, [(4, 200)]) == [200]


def test_long_drop_lowers_reference() -> None:
    tracker = UnreadTracker(3, settle_s=30)
    assert events_of(tracker, [(1, 0), (1, 31)]) == []
    assert tracker.reference == 1
    assert events_of(tracker, [(2, 40)]) == [40]


def test_close_suspends_drop_countdown() -> None:
    """Decision 23: time while the tab is closed does not count, but the countdown keeps running."""
    tracker = UnreadTracker(3, settle_s=30)
    assert events_of(tracker, [(0, 0)]) == []
    assert tracker.observe(0, open=False, now=20) is False
    assert events_of(tracker, [(0, 500), (0, 511)]) == []
    assert tracker.reference == 0
    assert events_of(tracker, [(1, 512)]) == [512]


def test_short_drop_before_long_close_keeps_reference() -> None:
    tracker = UnreadTracker(3, settle_s=30)
    assert events_of(tracker, [(0, 0)]) == []
    assert tracker.observe(0, open=False, now=2) is False
    assert events_of(tracker, [(0, 600), (3, 603)]) == []
    assert tracker.reference == 3


def test_pause_with_now_counts_until_pause() -> None:
    tracker = UnreadTracker(3, settle_s=30)
    assert events_of(tracker, [(0, 0)]) == []
    tracker.pause(now=10)
    assert events_of(tracker, [(0, 100), (0, 121)]) == []
    assert events_of(tracker, [(1, 122)]) == [122]


def test_pause_without_now_counts_until_last_observation() -> None:
    tracker = UnreadTracker(3, settle_s=30)
    assert events_of(tracker, [(0, 0), (0, 25)]) == []
    tracker.pause()
    assert events_of(tracker, [(0, 1000), (0, 1004)]) == []
    assert tracker.reference == 3
    assert events_of(tracker, [(0, 1006)]) == []
    assert tracker.reference == 0


# --- DisplayUnread (decision 22) --------------------------------------------------------------


def shown(display: DisplayUnread, unread: int, now: float, *, open: bool = True) -> int:
    return display.update(unread, open=open, now=now)


def test_display_rise_is_immediate_and_drop_waits() -> None:
    display = DisplayUnread(None, settle_s=5)
    assert shown(display, 1, 0) == 1
    assert shown(display, 0, 2) == 1
    assert display.deadline == 7
    assert shown(display, 1, 4) == 1
    assert display.deadline is None
    assert shown(display, 0, 10) == 1
    assert shown(display, 0, 15) == 0
    assert display.deadline is None
    assert shown(display, 4, 16) == 4


def test_display_blinking_stays_up() -> None:
    display = DisplayUnread(None, settle_s=5)
    t = 0.0
    while t < 60:
        assert shown(display, 1, t) == 1
        assert shown(display, 0, t + 2) == 1
        t += 4
    assert shown(display, 0, t) == 1  # the last drop since t - 2
    assert shown(display, 0, t + 3) == 0


def test_display_drop_from_higher_shows_latest_after_settle() -> None:
    display = DisplayUnread(None, settle_s=5)
    assert shown(display, 5, 0) == 5
    assert shown(display, 3, 1) == 5
    assert shown(display, 4, 3) == 5
    assert shown(display, 4, 6) == 4


def test_display_closed_tab_is_zero_and_reopen_starts_fresh() -> None:
    display = DisplayUnread(3, settle_s=5)
    assert shown(display, 0, 0, open=False) == 0
    assert display.deadline is None
    assert shown(display, 0, 1) == 0
    assert shown(display, 3, 2) == 3


def test_display_initial_holds_through_loading() -> None:
    display = DisplayUnread(3, settle_s=5)
    assert shown(display, 0, 0) == 3
    assert shown(display, 3, 1) == 3


def test_display_pause_drops_pending_drop() -> None:
    display = DisplayUnread(None, settle_s=5)
    assert shown(display, 2, 0) == 2
    assert shown(display, 0, 1) == 2
    display.pause()
    assert display.deadline is None
    assert shown(display, 0, 7) == 2  # the drop counted anew
    assert shown(display, 0, 12) == 0


# --- initial_reference ------------------------------------------------------------------------


def _data(messenger: dict[str, Any]) -> dict[str, Any]:
    return {"messenger": messenger, "whatsapp": {"unread": 0, "open": False}}


def test_initial_reference() -> None:
    assert initial_reference(_data({"unread": 2, "open": True}), "messenger") == 2
    assert initial_reference(_data({"unread": 2, "open": False}), "messenger") is None
    assert initial_reference(_data({"unread": True, "open": True}), "messenger") is None
    assert initial_reference(_data({"unread": "2", "open": True}), "messenger") is None
    assert initial_reference(_data({"unread": -1, "open": True}), "messenger") is None
    assert initial_reference(None, "messenger") is None
    assert initial_reference({"messenger": "x"}, "messenger") is None
    assert initial_reference({}, "whatsapp") is None


# --- MessengersSource under the Supervisor ----------------------------------------------------


@dataclass
class Rig:
    clock: FakeClock
    store: StateStore
    events: EventBus
    supervisor: Supervisor
    hub: BrowserHub
    server: TestServer
    http: aiohttp.ClientSession
    seen: EventSubscription

    @property
    def base_url(self) -> str:
        return f"http://{self.server.host}:{self.server.port}"

    def state(self) -> Any:
        return self.store.get(TOPIC)

    def new_items(self) -> list[Event]:
        out: list[Event] = []
        queue = self.seen._queue
        while not queue.empty():
            event = queue.get_nowait()
            if event.kind == "new_item":
                out.append(event)
        return out


@pytest.fixture
async def rigs() -> AsyncIterator[list[Rig]]:
    created: list[Rig] = []
    yield created
    for rig in created:
        await rig.supervisor.stop()
        await rig.hub.close()
        await rig.http.close()
        await rig.server.close()


async def build(
    rigs: list[Rig],
    *,
    db: Database | None = None,
    restore: bool = False,
    initial: dict[str, Any] | None = None,
    display_settle_s: float = 0.0,
) -> Rig:
    clock = FakeClock()
    db = db or Database(None)
    store = StateStore(db, clock)
    events = EventBus(clock)
    supervisor = Supervisor(store, events, clock)
    browser = BrowserConfig()
    hub = BrowserHub(clock=clock, browser=browser, events=events)

    def initial_data() -> dict[str, Any] | None:
        if initial is not None:
            return initial
        state = store.get(TOPIC)
        return None if state is None else state.data

    supervisor.add(
        MessengersSource(
            hub,
            browser,
            initial=initial_data,
            settle_s=30.0,
            display_settle_s=display_settle_s,
        )
    )
    if restore:
        store.restore()
    app = web.Application(middlewares=[auth_middleware(TOKEN)])
    app.add_routes(hub.routes())
    server = TestServer(app)
    await server.start_server()
    http = aiohttp.ClientSession()
    rig = Rig(clock, store, events, supervisor, hub, server, http, events.subscribe())
    rigs.append(rig)
    supervisor.start()
    return rig


async def send_tabs(ws: aiohttp.ClientWebSocketResponse, *tabs: tuple[str, str]) -> None:
    await ws.send_json(
        {
            "v": 1,
            "type": "tabs",
            "tabs": [
                {
                    "id": n,
                    "window_id": 1,
                    "url": url,
                    "title": title,
                    "active": False,
                    "group_id": -1,
                }
                for n, (url, title) in enumerate(tabs, start=1)
            ],
        }
    )


def has_data(rig: Rig, unread: int) -> bool:
    state = rig.state()
    return (
        state is not None
        and state.status == TopicStatus.OK
        and state.data is not None
        and state.data["messenger"]["unread"] == unread
    )


async def test_not_connected_is_unavailable(rigs: list[Rig]) -> None:
    rig = await build(rigs)
    await wait_until(lambda: rig.state().error.message == NOT_CONNECTED)
    state = rig.state()
    assert state.status == TopicStatus.ERROR
    assert state.error.kind == "unavailable"


async def test_restored_data_is_stale_while_not_connected(rigs: list[Rig]) -> None:
    db = Database(None)
    clock = FakeClock()
    seed = StateStore(db, clock)
    seed.register(TOPIC)
    seed.publish(TOPIC, build_messengers([tab(FB, "(3) Messenger")], BrowserWatch(), DEFAULT))
    rig = await build(rigs, db=db, restore=True)
    await wait_until(lambda: rig.state().error.message == NOT_CONNECTED)
    state = rig.state()
    assert state.status == TopicStatus.STALE
    assert state.data["messenger"] == {"unread": 3, "open": True}


async def test_publish_new_item_and_privacy(rigs: list[Rig]) -> None:
    rig = await build(rigs)
    ws, _ = await connect_extension(rig.http, rig.base_url, "chrome", token=TOKEN)
    await wait_until(lambda: rig.hub.connected)
    await asyncio.sleep(0.05)
    assert rig.state().status == TopicStatus.ERROR  # connection without a `tabs` frame: nothing new
    with capture_logs() as logs:
        await send_tabs(ws, (FB, "(3) Messenger"))
        await wait_until(lambda: has_data(rig, 3))
        assert rig.state().data == {
            "messenger": {"unread": 3, "open": True},
            "whatsapp": {"unread": 0, "open": False},
        }
        assert rig.new_items() == []  # warm-up
        rig.clock.advance(31)
        await send_tabs(ws, (FB, "(4) Messenger"))
        await wait_until(lambda: has_data(rig, 4))
        items = rig.new_items()
        assert [item.data for item in items] == [
            {"topic": "messengers", "id": "messenger", "title": "Messenger"}
        ]
        await send_tabs(ws, (FB, f"(5) {SECRET}"))
        await wait_until(lambda: has_data(rig, 5))
        items = rig.new_items()
        assert [item.data["title"] for item in items] == ["Messenger"]
    assert SECRET not in repr(rig.state())
    assert SECRET not in repr(items)
    assert SECRET not in repr(logs)
    await ws.close()


async def test_disconnect_is_stale_and_reconnect_same_count_is_quiet(rigs: list[Rig]) -> None:
    rig = await build(rigs)
    ws, _ = await connect_extension(rig.http, rig.base_url, "chrome", token=TOKEN)
    await send_tabs(ws, (FB, "(3) Messenger"), (WA, "(1) WhatsApp"))
    await wait_until(lambda: has_data(rig, 3))
    rig.clock.advance(31)
    await ws.close()
    await wait_until(lambda: rig.state().status == TopicStatus.STALE)
    assert rig.state().error.message == NOT_CONNECTED
    assert rig.state().data["whatsapp"] == {"unread": 1, "open": True}
    ws, _ = await connect_extension(rig.http, rig.base_url, "chrome", token=TOKEN)
    await send_tabs(ws, (FB, "Messenger"), (WA, "WhatsApp"))  # loading after connecting
    await wait_until(lambda: has_data(rig, 0))
    await send_tabs(ws, (FB, "(3) Messenger"), (WA, "(1) WhatsApp"))
    await wait_until(lambda: has_data(rig, 3))
    assert rig.new_items() == []
    await ws.close()


async def test_restart_with_same_count_is_quiet(rigs: list[Rig]) -> None:
    initial = {
        "messenger": {"unread": 3, "open": True},
        "whatsapp": {"unread": 0, "open": False},
    }
    rig = await build(rigs, initial=initial)
    ws, _ = await connect_extension(rig.http, rig.base_url, "chrome", token=TOKEN)
    await send_tabs(ws, (FB, "(3) Messenger"))
    await wait_until(lambda: has_data(rig, 3))
    rig.clock.advance(31)
    await send_tabs(ws, (FB, "(3) Messenger"), (WA, "WhatsApp"))
    await wait_until(lambda: rig.state().data["whatsapp"]["open"] is True)
    assert rig.new_items() == []
    await send_tabs(ws, (FB, "(4) Messenger"), (WA, "WhatsApp"))
    await wait_until(lambda: has_data(rig, 4))
    assert [item.data["id"] for item in rig.new_items()] == ["messenger"]
    await ws.close()


async def test_whatsapp_new_item(rigs: list[Rig]) -> None:
    rig = await build(rigs)
    ws, _ = await connect_extension(rig.http, rig.base_url, "chrome", token=TOKEN)
    await send_tabs(ws, (WA, "WhatsApp"))
    await wait_until(lambda: rig.state().status == TopicStatus.OK)
    rig.clock.advance(31)
    await send_tabs(ws, (WA, "(2) WhatsApp"))
    await wait_until(lambda: rig.state().data["whatsapp"]["unread"] == 2)
    assert [item.data for item in rig.new_items()] == [
        {"topic": "messengers", "id": "whatsapp", "title": "WhatsApp"}
    ]
    await ws.close()


async def test_settle_default_read_at_run(rigs: list[Rig], monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    events = EventBus(clock)
    browser = BrowserConfig()
    hub = BrowserHub(clock=clock, browser=browser, events=events)
    source = MessengersSource(hub, browser, initial=lambda: None)
    monkeypatch.setattr(messengers, "SETTLE_S", 0.0)
    supervisor = Supervisor(store, events, clock)
    supervisor.add(source)
    app = web.Application(middlewares=[auth_middleware(TOKEN)])
    app.add_routes(hub.routes())
    server = TestServer(app)
    await server.start_server()
    http = aiohttp.ClientSession()
    rig = Rig(clock, store, events, supervisor, hub, server, http, events.subscribe())
    rigs.append(rig)
    supervisor.start()
    ws, _ = await connect_extension(http, rig.base_url, "chrome", token=TOKEN)
    await send_tabs(ws, (FB, "(1) Messenger"))
    await wait_until(lambda: has_data(rig, 1))
    await send_tabs(ws, (FB, "(2) Messenger"))  # no warm-up with SETTLE_S = 0
    await wait_until(lambda: has_data(rig, 2))
    assert len(rig.new_items()) == 1
    await ws.close()


async def test_fresh_connection_without_frame_pauses_trackers(rigs: list[Rig]) -> None:
    """A disconnect merged with a reconnect in a single notification also interrupts the drop."""
    rig = await build(rigs)
    ws, _ = await connect_extension(rig.http, rig.base_url, "chrome", token=TOKEN)
    await send_tabs(ws, (FB, "(3) Messenger"))
    await wait_until(lambda: has_data(rig, 3))
    rig.clock.advance(31)
    await send_tabs(ws, (FB, "Messenger"))  # start of the drop
    await wait_until(lambda: has_data(rig, 0))
    rig.hub.on_connected()  # hub state as right after a new connection: no frame
    rig.hub.notify()
    await asyncio.sleep(0.05)
    rig.clock.advance(40)
    await send_tabs(ws, (FB, "Messenger"))  # without the pause the drop would be 40 s old
    await wait_until(lambda: has_data(rig, 0) and rig.hub.tabs is not None)
    await send_tabs(ws, (FB, "(3) Messenger"))
    await wait_until(lambda: has_data(rig, 3))
    assert rig.new_items() == []
    await ws.close()


async def test_blinking_title_keeps_topic_count(
    rigs: list[Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Decision 22: a title flashing between a number and a sender name keeps the topic."""
    drops: list[float | None] = []

    class RecordingDisplay(DisplayUnread):
        def update(self, unread: int, *, open: bool, now: float) -> int:
            shown = super().update(unread, open=open, now=now)
            if unread == 0:
                drops.append(self.deadline)
            return shown

    monkeypatch.setattr(messengers, "DisplayUnread", RecordingDisplay)
    rig = await build(rigs, display_settle_s=5.0)
    ws, _ = await connect_extension(rig.http, rig.base_url, "chrome", token=TOKEN)
    await send_tabs(ws, (FB, "(1) Messenger | Facebook"))
    await wait_until(lambda: has_data(rig, 1))
    changes = rig.store.subscribe()
    saved: list[str] = []
    save_topic = rig.store._db.save_topic

    def counting_save(name: str, data: dict[str, Any], updated_at: Any) -> None:
        saved.append(name)
        save_topic(name, data, updated_at)

    rig.store._db.save_topic = counting_save  # type: ignore[method-assign]
    for _ in range(5):
        rig.clock.advance(2)
        await send_tabs(ws, (FB, "Nadawca"))
        await asyncio.sleep(0.02)
        rig.clock.advance(2)
        await send_tabs(ws, (FB, "(1) Messenger | Facebook"))
        await asyncio.sleep(0.02)
    assert has_data(rig, 1)
    assert TOPIC not in changes._pending  # the topic never changed to 0
    assert TOPIC not in saved  # no SQLite write on every frame
    # The "Nadawca" frames reached the source and each started the drop countdown (Messenger).
    assert len([deadline for deadline in drops if deadline is not None]) >= 5
    changes.close()
    await ws.close()


async def test_drop_published_by_timer_without_new_frame(rigs: list[Rig]) -> None:
    rig = await build(rigs, display_settle_s=0.05)
    ws, _ = await connect_extension(rig.http, rig.base_url, "chrome", token=TOKEN)
    await send_tabs(ws, (FB, "(2) Messenger"))
    await wait_until(lambda: has_data(rig, 2))
    await send_tabs(ws, (FB, "Messenger"))
    await wait_until(lambda: rig.hub.tabs is not None and rig.hub.tabs[0].title == "Messenger")
    await asyncio.sleep(0.02)
    assert has_data(rig, 2)
    rig.clock.advance(1)  # source clock past the deadline; the timer publishes the drop itself
    await wait_until(lambda: has_data(rig, 0))
    assert rig.new_items() == []
    await ws.close()


async def test_closed_tab_is_zero_immediately(rigs: list[Rig]) -> None:
    rig = await build(rigs, display_settle_s=5.0)
    ws, _ = await connect_extension(rig.http, rig.base_url, "chrome", token=TOKEN)
    await send_tabs(ws, (FB, "(2) Messenger"))
    await wait_until(lambda: has_data(rig, 2))
    await send_tabs(ws)
    await wait_until(lambda: rig.state().data["messenger"] == {"unread": 0, "open": False})
    await ws.close()


@pytest.mark.parametrize("first", [0, 1])
def test_warmup_with_blinking_title_keeps_max(first: int) -> None:
    """Decision 24: starting during 1↔0 flashing does not lower the reference point."""
    tracker = UnreadTracker(None, settle_s=30)
    steps = [((first + n) % 2, 2.0 * n) for n in range(60)]
    assert events_of(tracker, steps) == []
    assert tracker.reference == 1
