"""BrowserHub: meet_join, binding the auto-join result to event_id, timers (§5.5, decision 16)."""

import asyncio
from typing import Any

import aiohttp
import pytest
from aiohttp.test_utils import TestClient
from structlog.testing import capture_logs

from tests.helpers.clock import FakeClock
from tests.helpers.extension import connect_extension, next_json
from tests.helpers.wait import wait_until
from tests.modules.browser.test_hub import TOKEN, AiohttpClient, base_url, make_app
from zerknij.core.events import Event, EventBus, EventSubscription
from zerknij.modules.browser.config import BrowserConfig
from zerknij.modules.browser.hub import BrowserHub

MEET_URL = "https://meet.google.com/abc-defg-hij"
PATH = "/abc-defg-hij"
SECRET = "SEKRET"


class FakeTimer:
    def __init__(self, delay: float, callback: Any) -> None:
        self.delay = delay
        self.callback = callback
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class FakeCallLater:
    def __init__(self) -> None:
        self.timers: list[FakeTimer] = []

    def __call__(self, delay: float, callback: Any) -> FakeTimer:
        timer = FakeTimer(delay, callback)
        self.timers.append(timer)
        return timer


def make_hub(events: EventBus, call_later: FakeCallLater) -> BrowserHub:
    return BrowserHub(
        clock=FakeClock(), browser=BrowserConfig(), events=events, call_later=call_later
    )


async def connected(
    aiohttp_client: AiohttpClient, hub: BrowserHub
) -> aiohttp.ClientWebSocketResponse:
    client: TestClient[Any, Any] = await aiohttp_client(make_app(hub))
    ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    await wait_until(lambda: hub.connected)
    return ws


async def arm(
    hub: BrowserHub,
    ws: aiohttp.ClientWebSocketResponse,
    *,
    event_id: str = "e1",
    autojoin: bool = True,
) -> bool:
    task = asyncio.create_task(hub.meet_join(MEET_URL, event_id=event_id))
    cmd = await next_json(ws)
    assert cmd["name"] == "meet_join" and cmd["params"] == {"url": MEET_URL}
    await ws.send_json(
        {
            "v": 1,
            "type": "cmd_result",
            "id": cmd["id"],
            "ok": True,
            "result": {"autojoin": autojoin},
        }
    )
    return await task


async def next_event(sub: EventSubscription, timeout: float = 1.0) -> Event:
    return await asyncio.wait_for(sub.next(), timeout)


async def assert_no_event(sub: EventSubscription, timeout: float = 0.1) -> None:
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(sub.next(), timeout)


async def send_result(ws: aiohttp.ClientWebSocketResponse, kind: str, data: dict[str, Any]) -> None:
    await ws.send_json({"v": 1, "type": "event", "kind": kind, "data": data})


async def test_meet_join_arms_timer_only_on_autojoin(aiohttp_client: AiohttpClient) -> None:
    call_later = FakeCallLater()
    hub = make_hub(EventBus(FakeClock()), call_later)
    ws = await connected(aiohttp_client, hub)
    assert await arm(hub, ws, autojoin=True) is True
    assert [t.delay for t in call_later.timers] == [60.0]
    assert await arm(hub, ws, autojoin=False) is False
    assert len(call_later.timers) == 1  # no new timer
    await ws.close()


async def test_autojoin_failed_emits_event_and_cancels_timer(aiohttp_client: AiohttpClient) -> None:
    events = EventBus(FakeClock())
    call_later = FakeCallLater()
    hub = make_hub(events, call_later)
    ws = await connected(aiohttp_client, hub)
    sub = events.subscribe()
    await arm(hub, ws, event_id="e1")
    await send_result(
        ws, "meet_autojoin_failed", {"path": "/ABC-defg-hij", "reason": "no_join_button"}
    )
    event = await next_event(sub)
    assert event.kind == "meet.autojoin_failed"
    assert event.data == {"event_id": "e1", "reason": "no_join_button"}
    assert call_later.timers[0].cancelled is True
    await ws.close()


async def test_unknown_reason_becomes_unknown(aiohttp_client: AiohttpClient) -> None:
    events = EventBus(FakeClock())
    hub = make_hub(events, FakeCallLater())
    ws = await connected(aiohttp_client, hub)
    sub = events.subscribe()
    await arm(hub, ws, event_id="e1")
    await send_result(ws, "meet_autojoin_failed", {"path": PATH, "reason": "inny"})
    event = await next_event(sub)
    assert event.data == {"event_id": "e1", "reason": "unknown"}
    await ws.close()


async def test_meet_joined_cancels_timer_without_event(aiohttp_client: AiohttpClient) -> None:
    events = EventBus(FakeClock())
    call_later = FakeCallLater()
    hub = make_hub(events, call_later)
    ws = await connected(aiohttp_client, hub)
    sub = events.subscribe()
    await arm(hub, ws, event_id="e1")
    await send_result(ws, "meet_joined", {"path": PATH})
    await assert_no_event(sub)
    assert call_later.timers[0].cancelled is True
    await ws.close()


async def test_result_for_unknown_path_emits_nothing(aiohttp_client: AiohttpClient) -> None:
    events = EventBus(FakeClock())
    hub = make_hub(events, FakeCallLater())
    ws = await connected(aiohttp_client, hub)
    sub = events.subscribe()
    with capture_logs() as logs:
        await send_result(
            ws, "meet_autojoin_failed", {"path": "/inna-sciezka", "reason": "no_prejoin"}
        )
        await wait_until(lambda: any(e["event"] == "chrome_meet_result" for e in logs))
    await assert_no_event(sub)
    entry = next(e for e in logs if e["event"] == "chrome_meet_result")
    assert entry["matched"] is False
    await ws.close()


async def test_no_result_timer_emits(aiohttp_client: AiohttpClient) -> None:
    events = EventBus(FakeClock())
    call_later = FakeCallLater()
    hub = make_hub(events, call_later)
    ws = await connected(aiohttp_client, hub)
    sub = events.subscribe()
    await arm(hub, ws, event_id="e1")
    call_later.timers[0].callback()  # firing the missing-result timer
    event = await next_event(sub)
    assert event.data == {"event_id": "e1", "reason": "no_result"}
    await ws.close()


async def test_close_cancels_timer_and_silences_late_callbacks(
    aiohttp_client: AiohttpClient,
) -> None:
    events = EventBus(FakeClock())
    call_later = FakeCallLater()
    hub = make_hub(events, call_later)
    ws = await connected(aiohttp_client, hub)
    sub = events.subscribe()
    await arm(hub, ws, event_id="e1")
    await hub.close()
    assert call_later.timers[0].cancelled is True
    call_later.timers[0].callback()  # late firing
    hub.on_event("meet_autojoin_failed", {"path": PATH, "reason": "no_join_button"})
    await assert_no_event(sub)


async def test_path_not_in_logs(aiohttp_client: AiohttpClient) -> None:
    events = EventBus(FakeClock())
    hub = make_hub(events, FakeCallLater())
    ws = await connected(aiohttp_client, hub)
    with capture_logs() as logs:
        await arm(hub, ws, event_id="e1")
        await send_result(
            ws, "meet_autojoin_failed", {"path": f"/{SECRET}-defg-hij", "reason": "x"}
        )
        await wait_until(lambda: any(e["event"] == "chrome_meet_result" for e in logs))
    assert SECRET not in repr(logs)
    await ws.close()
