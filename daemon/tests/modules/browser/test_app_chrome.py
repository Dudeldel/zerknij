"""Whole daemon with the Chrome extension: open_or_focus via the hub, fallback, errors (M4, §9)."""

import asyncio
from pathlib import Path
from typing import Any

import aiohttp
import httpx
import pytest
import respx

from tests.helpers.browser import browser_hub
from tests.helpers.config import make_secrets
from tests.helpers.extension import connect_extension, next_json
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.jira_fixtures import ALL_STATUSES, SITE, jira_config, status_list
from tests.helpers.jira_fixtures import CREDENTIALS as JIRA_CREDENTIALS
from tests.helpers.opener import RecordingOpener
from tests.helpers.wait import wait_until
from tests.test_app import AUTH, TOKEN, RecordingFactory, make_daemon
from zerknij import app
from zerknij.contracts.browser import URL_OPENER
from zerknij.modules import browser as browser_module
from zerknij.modules.browser import hub as browser_mod
from zerknij.modules.browser.hub import ExtensionUrlOpener

pytestmark = pytest.mark.linux_only

ISSUE_URL = f"{SITE}/browse/DEMO-101"


def mock_jira(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{SITE}/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=status_list(ALL_STATUSES))
    )
    respx_mock.post(f"{SITE}/rest/api/3/search/jql").mock(
        return_value=httpx.Response(200, json={"issues": [], "isLast": True})
    )


def build(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[app.Daemon, RecordingOpener]:
    opener = RecordingOpener()
    monkeypatch.setattr(browser_module, "ChromeOpener", lambda *_a, **_k: opener)
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        jira=jira_config(),
        secrets=make_secrets(jira=JIRA_CREDENTIALS),
        http_factory=RecordingFactory(),
    )
    return daemon, opener


def base_url(daemon: app.Daemon) -> str:
    return f"http://127.0.0.1:{daemon.server.bound_port}"


def session_active(daemon: app.Daemon) -> bool:
    state = daemon.store.get("session")
    return state is not None and state.data is not None and state.data.get("state") == "active"


async def post_action(
    http: aiohttp.ClientSession, daemon: app.Daemon, name: str, params: dict[str, Any]
) -> tuple[int, dict[str, Any]]:
    async with http.post(f"{base_url(daemon)}/api/v1/actions/{name}", json=params) as resp:
        return resp.status, await resp.json()


async def test_wiring_and_config(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, respx_mock: respx.MockRouter
) -> None:
    mock_jira(respx_mock)
    await export_desktop(private_bus)
    daemon, _opener = build(private_bus, tmp_path, monkeypatch)
    assert daemon.extensions["chrome"] is browser_hub(daemon)
    assert isinstance(daemon.services[URL_OPENER], ExtensionUrlOpener)
    await daemon.start()
    try:
        async with aiohttp.ClientSession(headers=AUTH) as http:
            async with aiohttp.ClientSession() as anon:
                refused = await anon.get(f"{base_url(daemon)}/ext/chrome")
                assert refused.status == 401
            ws, config = await connect_extension(http, base_url(daemon), "chrome", token=TOKEN)
            assert config["watch"] == {
                "messenger": ["https://www.facebook.com/messages/*"],
                "whatsapp": ["https://web.whatsapp.com/*"],
            }
            assert config["meet"] == {"microphone": False, "camera": False}
            await ws.close()
    finally:
        await daemon.stop()


async def test_jira_open_focuses_tab_through_extension(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, respx_mock: respx.MockRouter
) -> None:
    mock_jira(respx_mock)
    await export_desktop(private_bus)
    daemon, opener = build(private_bus, tmp_path, monkeypatch)
    await daemon.start()
    try:
        await wait_until(lambda: session_active(daemon), 3)
        async with aiohttp.ClientSession(headers=AUTH) as http:
            ws, _ = await connect_extension(http, base_url(daemon), "chrome", token=TOKEN)
            await wait_until(lambda: browser_hub(daemon).connected)
            task = asyncio.create_task(post_action(http, daemon, "jira.open", {"key": "DEMO-101"}))
            cmd = await next_json(ws)
            assert cmd["name"] == "open_or_focus"
            assert cmd["params"] == {"url": ISSUE_URL, "match": ISSUE_URL}
            await ws.send_json(
                {
                    "v": 1,
                    "type": "cmd_result",
                    "id": cmd["id"],
                    "ok": True,
                    "result": {"created": False},
                }
            )
            status_code, body = await task
            assert status_code == 200, body
            assert body["result"] == {}
            assert opener.urls == []
            await ws.close()
    finally:
        await daemon.stop()


async def test_jira_open_command_failure_is_502(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, respx_mock: respx.MockRouter
) -> None:
    mock_jira(respx_mock)
    await export_desktop(private_bus)
    daemon, opener = build(private_bus, tmp_path, monkeypatch)
    await daemon.start()
    try:
        await wait_until(lambda: session_active(daemon), 3)
        async with aiohttp.ClientSession(headers=AUTH) as http:
            ws, _ = await connect_extension(http, base_url(daemon), "chrome", token=TOKEN)
            await wait_until(lambda: browser_hub(daemon).connected)
            task = asyncio.create_task(post_action(http, daemon, "jira.open", {"key": "DEMO-101"}))
            cmd = await next_json(ws)
            await ws.send_json(
                {
                    "v": 1,
                    "type": "cmd_result",
                    "id": cmd["id"],
                    "ok": False,
                    "error": {"code": "failed", "message": "SEKRET"},
                }
            )
            status_code, body = await task
            assert status_code == 502
            assert body["error"]["code"] == "failed"
            assert "SEKRET" not in str(body)
            assert opener.urls == []
            await ws.close()
    finally:
        await daemon.stop()


async def test_jira_open_timeout_is_504(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, respx_mock: respx.MockRouter
) -> None:
    mock_jira(respx_mock)
    monkeypatch.setattr(browser_mod, "OPEN_TIMEOUT_S", 0.1)
    await export_desktop(private_bus)
    daemon, opener = build(private_bus, tmp_path, monkeypatch)
    await daemon.start()
    try:
        await wait_until(lambda: session_active(daemon), 3)
        async with aiohttp.ClientSession(headers=AUTH) as http:
            ws, _ = await connect_extension(http, base_url(daemon), "chrome", token=TOKEN)
            await wait_until(lambda: browser_hub(daemon).connected)
            task = asyncio.create_task(post_action(http, daemon, "jira.open", {"key": "DEMO-101"}))
            _cmd = await next_json(ws)  # no reply
            status_code, body = await task
            assert status_code == 504
            assert body["error"]["code"] == "timeout"
            assert opener.urls == []
            await ws.close()
    finally:
        await daemon.stop()


async def test_jira_open_without_extension_uses_fallback(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, respx_mock: respx.MockRouter
) -> None:
    mock_jira(respx_mock)
    await export_desktop(private_bus)
    daemon, opener = build(private_bus, tmp_path, monkeypatch)
    await daemon.start()
    try:
        await wait_until(lambda: session_active(daemon), 3)
        async with aiohttp.ClientSession(headers=AUTH) as http:
            ws, _ = await connect_extension(http, base_url(daemon), "chrome", token=TOKEN)
            await wait_until(lambda: browser_hub(daemon).connected)
            await ws.close()
            await wait_until(lambda: not browser_hub(daemon).connected)
            status_code, body = await post_action(http, daemon, "jira.open", {"key": "DEMO-101"})
            assert status_code == 200, body
            assert body["result"] == {}
            assert opener.urls == [ISSUE_URL]
    finally:
        await daemon.stop()
