"""BrowserHub: `config`, filter of watched tabs and privacy of `tabs` frames (M4, §8.1, §12)."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestClient
from structlog.testing import capture_logs

from tests.helpers.clock import FakeClock
from tests.helpers.extension import connect_extension
from tests.helpers.wait import wait_until
from zerknij.api.auth import auth_middleware
from zerknij.core.events import EventBus
from zerknij.modules.browser.config import BrowserConfig, MeetConfig
from zerknij.modules.browser.hub import BrowserHub

TOKEN = "t" * 40
SECRET = "SEKRET"

AiohttpClient = Callable[[web.Application], Awaitable[TestClient[Any, Any]]]


def make_hub(browser: BrowserConfig | None = None) -> BrowserHub:
    clock = FakeClock()
    return BrowserHub(clock=clock, browser=browser or BrowserConfig(), events=EventBus(clock))


def make_app(hub: BrowserHub) -> web.Application:
    app = web.Application(middlewares=[auth_middleware(TOKEN)])
    app.add_routes(hub.routes())
    return app


def base_url(client: TestClient[Any, Any]) -> str:
    return f"http://{client.host}:{client.port}"


def messenger_tab(**over: Any) -> dict[str, Any]:
    tab = {
        "id": 1,
        "window_id": 2,
        "url": "https://www.facebook.com/messages/e2ee/t/1",
        "title": "(3) Messenger",
        "active": True,
        "group_id": -1,
    }
    tab.update(over)
    return tab


async def test_config_payload_has_watch_and_meet(aiohttp_client: AiohttpClient) -> None:
    hub = make_hub()
    client = await aiohttp_client(make_app(hub))
    ws, config = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    assert config == {
        "v": 1,
        "type": "config",
        "watch": {
            "messenger": ["https://www.facebook.com/messages/*"],
            "whatsapp": ["https://web.whatsapp.com/*"],
        },
        "meet": {"microphone": False, "camera": False},
    }
    await ws.close()


async def test_config_meet_reflects_config(aiohttp_client: AiohttpClient) -> None:
    hub = make_hub(BrowserConfig(meet=MeetConfig(microphone=True)))
    client = await aiohttp_client(make_app(hub))
    ws, config = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    assert config["meet"] == {"microphone": True, "camera": False}
    await ws.close()


async def test_tabs_keeps_only_watched_and_drops_the_rest(aiohttp_client: AiohttpClient) -> None:
    hub = make_hub()
    client = await aiohttp_client(make_app(hub))
    ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    subscription = hub.subscribe()
    await subscription.wait()  # the first one returns right away
    with capture_logs() as logs:
        await ws.send_json(
            {
                "v": 1,
                "type": "tabs",
                "tabs": [
                    messenger_tab(),
                    {
                        "id": 2,
                        "window_id": 2,
                        "url": f"https://example.com/{SECRET}",
                        "title": SECRET,
                        "active": False,
                        "group_id": -1,
                    },
                ],
            }
        )
        await wait_until(lambda: hub.tabs is not None)
    assert hub.tabs is not None
    assert [tab.url for tab in hub.tabs] == ["https://www.facebook.com/messages/e2ee/t/1"]
    dropped = [entry for entry in logs if entry["event"] == "chrome_tabs_dropped"]
    assert len(dropped) == 1 and dropped[0]["count"] == 1
    assert SECRET not in repr(logs)
    async with asyncio.timeout(2):
        await subscription.wait()  # the frame woke the subscription
    await ws.close()


async def test_invalid_frames_do_not_touch_state_or_leak_content(
    aiohttp_client: AiohttpClient,
) -> None:
    hub = make_hub()
    client = await aiohttp_client(make_app(hub))
    ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    await ws.send_json({"v": 1, "type": "tabs", "tabs": [messenger_tab()]})
    await wait_until(lambda: hub.tabs is not None)
    baseline = hub.tabs
    bad_frames = [
        {"v": 1, "type": "tabs", "tabs": [messenger_tab(title=SECRET * 300)]},
        {"v": 1, "type": "tabs", "tabs": [messenger_tab(id="x", title=SECRET)]},
        {"v": 1, "type": "tabs", "tabs": f"{SECRET}-not-a-list"},
        {
            "v": 1,
            "type": "tabs",
            "tabs": [messenger_tab(id=n, title=SECRET) for n in range(501)],
        },
    ]
    with capture_logs() as logs:
        for frame in bad_frames:
            await ws.send_json(frame)
        await wait_until(lambda: len(_events(logs, "chrome_tabs_invalid")) == len(bad_frames))
        invalid = _events(logs, "chrome_tabs_invalid")
    assert hub.tabs is baseline
    assert len(invalid) == len(bad_frames)
    for entry in invalid:
        assert entry["errors"] >= 1
        assert isinstance(entry["error_type"], str) and entry["error_type"]
    assert SECRET not in repr(logs)
    await ws.close()


async def test_reconnect_clears_tabs_until_first_frame(aiohttp_client: AiohttpClient) -> None:
    hub = make_hub()
    client = await aiohttp_client(make_app(hub))
    ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    await ws.send_json({"v": 1, "type": "tabs", "tabs": [messenger_tab()]})
    await wait_until(lambda: hub.tabs is not None)
    await ws.close()
    await wait_until(lambda: not hub.connected)
    assert hub.tabs is None
    ws2, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    await wait_until(lambda: hub.connected)
    assert hub.tabs is None
    await ws2.close()


def _events(logs: list[dict[str, Any]], event: str) -> list[dict[str, Any]]:
    return [entry for entry in logs if entry["event"] == event]
