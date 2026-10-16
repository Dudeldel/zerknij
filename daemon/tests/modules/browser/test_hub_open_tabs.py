"""BrowserHub.open_tabs (`browser.tabs` step): command, Chrome start without extension, checks."""

import asyncio
from collections.abc import Mapping
from typing import Any

import aiohttp
import pytest
from aiohttp.test_utils import TestClient
from structlog.testing import capture_logs

from tests.helpers.clock import FakeClock
from tests.helpers.extension import connect_extension, next_json
from tests.helpers.wait import wait_until
from tests.modules.browser.test_hub import TOKEN, AiohttpClient, base_url, make_app
from zerknij.core.events import EventBus
from zerknij.hubs.base import ExtensionUnavailable, to_action_error
from zerknij.modules.browser import hub as browser_mod
from zerknij.modules.browser.config import BrowserConfig
from zerknij.platform.launcher import LaunchError

SECRET = "ja@example.invalid"
TABS: list[Mapping[str, str]] = [
    {"url": "https://www.facebook.com/messages/"},
    {"url": f"https://mail.google.com/mail/u/?authuser={SECRET}", "title": SECRET},
    {"url": "https://web.whatsapp.com/"},
]


def make_hub(**kwargs: Any) -> browser_mod.BrowserHub:
    return browser_mod.BrowserHub(
        clock=FakeClock(), browser=BrowserConfig(), events=EventBus(FakeClock()), **kwargs
    )


async def reply_open_tabs(
    ws: aiohttp.ClientWebSocketResponse, result: dict[str, Any]
) -> dict[str, Any]:
    cmd = await next_json(ws)
    assert cmd["name"] == "open_tabs"
    await ws.send_json(
        {"v": 1, "type": "cmd_result", "id": cmd["id"], "ok": True, "result": result}
    )
    return cmd


async def test_connected_sends_command(aiohttp_client: AiohttpClient) -> None:
    hub = make_hub()
    client: TestClient[Any, Any] = await aiohttp_client(make_app(hub))
    ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    await wait_until(lambda: hub.connected)
    with capture_logs() as logs:
        task = asyncio.create_task(hub.open_tabs(TABS))
        cmd = await reply_open_tabs(ws, {"created": 2})
        assert await task == {"created": 2}
    assert cmd["params"] == {"tabs": [dict(tab) for tab in TABS]}
    (entry,) = [log for log in logs if log["event"] == "chrome_open_tabs"]
    assert (entry["tabs"], entry["created"]) == (3, 2)
    assert SECRET not in repr(logs)
    assert "facebook" not in repr(logs)
    await ws.close()


async def test_title_none_is_left_out(aiohttp_client: AiohttpClient) -> None:
    hub = make_hub()
    client: TestClient[Any, Any] = await aiohttp_client(make_app(hub))
    ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    await wait_until(lambda: hub.connected)
    task = asyncio.create_task(
        hub.open_tabs([{"url": "https://a.example.invalid/", "title": None}])
    )
    cmd = await reply_open_tabs(ws, {"created": 0})
    assert await task == {"created": 0}
    assert cmd["params"] == {"tabs": [{"url": "https://a.example.invalid/"}]}
    await ws.close()


@pytest.mark.parametrize("bad", [True, -1, "2", None])
async def test_non_count_result_is_zero(aiohttp_client: AiohttpClient, bad: Any) -> None:
    hub = make_hub()
    client: TestClient[Any, Any] = await aiohttp_client(make_app(hub))
    ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    await wait_until(lambda: hub.connected)
    task = asyncio.create_task(hub.open_tabs(TABS))
    await reply_open_tabs(ws, {"created": bad})
    assert await task == {"created": 0}
    await ws.close()


async def test_launch_with_first_url_then_command_when_disconnected(
    aiohttp_client: AiohttpClient,
) -> None:
    hub = make_hub()
    client: TestClient[Any, Any] = await aiohttp_client(make_app(hub))
    launched: list[str] = []
    holder: dict[str, aiohttp.ClientWebSocketResponse] = {}

    async def launch(url: str) -> None:
        launched.append(url)
        ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
        holder["ws"] = ws

    hub._launch_browser = launch  # type: ignore[attr-defined]
    task = asyncio.create_task(hub.open_tabs(TABS))
    await wait_until(lambda: "ws" in holder)
    cmd = await reply_open_tabs(holder["ws"], {"created": 2})
    assert await task == {"created": 2}
    assert launched == [TABS[0]["url"]]
    # The whole list goes to the extension: it finds the tab with the first address already open.
    assert cmd["params"] == {"tabs": [dict(tab) for tab in TABS]}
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
        await hub.open_tabs(TABS)
    assert excinfo.value.message == "Chrome: rozszerzenie nie połączyło się w 0.1 s"
    assert to_action_error(excinfo.value).code == "unavailable"


async def test_no_launch_browser_is_unavailable() -> None:
    hub = make_hub()
    with pytest.raises(ExtensionUnavailable, match="rozszerzenie niepołączone"):
        await hub.open_tabs(TABS)


async def test_launch_error_propagates() -> None:
    async def launch(_url: str) -> None:
        raise LaunchError("x")

    hub = make_hub(launch_browser=launch)
    with pytest.raises(LaunchError, match="x"):
        await hub.open_tabs(TABS)


async def test_timeout_is_the_tab_group_budget(
    aiohttp_client: AiohttpClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser_mod, "TAB_GROUP_TIMEOUT_S", 0.1)
    hub = make_hub()
    client: TestClient[Any, Any] = await aiohttp_client(make_app(hub))
    ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    await wait_until(lambda: hub.connected)
    with pytest.raises(browser_mod.ExtensionError) as excinfo:
        await hub.open_tabs(TABS)  # the extension does not respond
    assert to_action_error(excinfo.value).code == "timeout"
    await ws.close()


@pytest.mark.parametrize(
    ("tabs", "match"),
    [
        ([], "1–20 kart"),
        ([{"url": f"https://x{n}.example/"} for n in range(21)], "1–20 kart"),
        ([{"url": "javascript:alert(1)"}], "adresu http"),
        ([{"url": "--renderer-cmd-prefix=x"}], "adresu http"),
        ([{"title": "a"}], "adresu http"),
        ([{"url": 5}], "adresu http"),
        (["https://a.example/"], "adresu http"),
        ([{"url": "https://a.example/", "title": ""}], "1–200"),
        ([{"url": "https://a.example/", "title": "a" * 201}], "1–200"),
        ([{"url": "https://a.example/", "title": "a\nb"}], "1–200"),
        ([{"url": "https://a.example/", "title": 5}], "1–200"),
    ],
)
async def test_validation_errors(tabs: list[Any], match: str) -> None:
    async def launch(_url: str) -> None:
        raise AssertionError("validation before Chrome starts")

    hub = make_hub(launch_browser=launch)
    with pytest.raises(ValueError, match=match):
        await hub.open_tabs(tabs)
