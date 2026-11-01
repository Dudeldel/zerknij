"""BrowserHub.tab_group: command, Chrome start without the extension, validation, budget (§9)."""

import asyncio
from typing import Any

import aiohttp
import pytest
from aiohttp.test_utils import TestClient

from tests.helpers.clock import FakeClock
from tests.helpers.extension import connect_extension, next_json
from tests.helpers.wait import wait_until
from tests.modules.browser.test_hub import TOKEN, AiohttpClient, base_url, make_app
from zerknij.core.actions import ACTION_TIMEOUT_S
from zerknij.core.events import EventBus
from zerknij.hubs.base import ExtensionUnavailable, to_action_error
from zerknij.modules.browser import hub as browser_mod
from zerknij.modules.browser.config import BrowserConfig
from zerknij.modules.browser.hub import (
    TAB_GROUP_CONNECT_S,
    TAB_GROUP_TIMEOUT_S,
    BrowserHub,
)
from zerknij.platform.launcher import LaunchError
from zerknij.platform.linux.launcher import LAUNCH_CHECK_S

pytestmark = pytest.mark.linux_only

URLS = [
    "https://mail.google.com/",
    "https://chat.google.com/",
    "https://www.messenger.com/",
    "https://web.whatsapp.com/",
]


def make_hub(**kwargs: Any) -> BrowserHub:
    return BrowserHub(
        clock=FakeClock(), browser=BrowserConfig(), events=EventBus(FakeClock()), **kwargs
    )


async def reply_tab_group(
    ws: aiohttp.ClientWebSocketResponse, result: dict[str, Any]
) -> dict[str, Any]:
    cmd = await next_json(ws)
    assert cmd["name"] == "tab_group"
    await ws.send_json(
        {"v": 1, "type": "cmd_result", "id": cmd["id"], "ok": True, "result": result}
    )
    return cmd


async def test_connected_sends_command(aiohttp_client: AiohttpClient) -> None:
    hub = make_hub()
    client: TestClient[Any, Any] = await aiohttp_client(make_app(hub))
    ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    await wait_until(lambda: hub.connected)
    task = asyncio.create_task(hub.tab_group("komunikacja", "blue", URLS))
    cmd = await reply_tab_group(ws, {"created": 2})
    assert cmd["params"] == {"title": "komunikacja", "color": "blue", "urls": URLS}
    assert await task == {"created": 2}
    await ws.close()


@pytest.mark.parametrize("bad", [True, -1])
async def test_non_count_result_is_zero(aiohttp_client: AiohttpClient, bad: Any) -> None:
    hub = make_hub()
    client: TestClient[Any, Any] = await aiohttp_client(make_app(hub))
    ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    await wait_until(lambda: hub.connected)
    task = asyncio.create_task(hub.tab_group("komunikacja", "blue", URLS))
    await reply_tab_group(ws, {"created": bad})
    assert await task == {"created": 0}
    await ws.close()


async def test_launch_then_command_when_disconnected(aiohttp_client: AiohttpClient) -> None:
    hub = make_hub()
    client: TestClient[Any, Any] = await aiohttp_client(make_app(hub))
    launched: list[str] = []
    holder: dict[str, aiohttp.ClientWebSocketResponse] = {}

    async def launch(url: str) -> None:
        launched.append(url)
        ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
        holder["ws"] = ws

    hub._launch_browser = launch  # type: ignore[attr-defined]
    task = asyncio.create_task(hub.tab_group("komunikacja", "blue", URLS))
    await wait_until(lambda: "ws" in holder)
    await reply_tab_group(holder["ws"], {"created": 4})
    assert await task == {"created": 4}
    assert launched == [URLS[0]]
    await holder["ws"].close()


async def test_launch_without_connection_is_unavailable(
    aiohttp_client: AiohttpClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser_mod, "TAB_GROUP_CONNECT_S", 0.1)
    hub = make_hub()
    await aiohttp_client(make_app(hub))

    async def launch(_url: str) -> None:
        return None  # Chrome "does not connect"

    hub._launch_browser = launch  # type: ignore[attr-defined]
    with pytest.raises(ExtensionUnavailable) as excinfo:
        await hub.tab_group("komunikacja", "blue", URLS)
    assert excinfo.value.message == "Chrome: rozszerzenie nie połączyło się w 0.1 s"
    assert to_action_error(excinfo.value).code == "unavailable"


async def test_no_launch_browser_is_unavailable() -> None:
    hub = make_hub()
    with pytest.raises(ExtensionUnavailable, match="rozszerzenie niepołączone"):
        await hub.tab_group("komunikacja", "blue", URLS)


async def test_launch_error_propagates() -> None:
    async def launch(_url: str) -> None:
        raise LaunchError("x")

    hub = make_hub(launch_browser=launch)
    with pytest.raises(LaunchError, match="x"):
        await hub.tab_group("komunikacja", "blue", URLS)


@pytest.mark.parametrize(
    ("title", "color", "urls", "match"),
    [
        ("komunikacja", "black", URLS, "nieznany kolor"),
        ("", "blue", URLS, "1–64 znaki"),
        ("komunikacja", "blue", [f"https://x{n}.example/" for n in range(21)], "1–20 adresów"),
        ("komunikacja", "blue", ["javascript:alert(1)"], "1–20 adresów"),
    ],
)
async def test_validation_errors(title: str, color: str, urls: list[str], match: str) -> None:
    hub = make_hub()
    with pytest.raises(ValueError, match=match):
        await hub.tab_group(title, color, urls)


def test_budget_fits_action_timeout() -> None:
    assert TAB_GROUP_CONNECT_S + TAB_GROUP_TIMEOUT_S + LAUNCH_CHECK_S < ACTION_TIMEOUT_S
