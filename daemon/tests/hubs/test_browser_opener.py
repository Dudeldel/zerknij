"""ExtensionUrlOpener: fallback bez rozszerzenia, komenda przy połączeniu, błędy bez treści."""

import asyncio

import aiohttp
import pytest
from aiohttp.test_utils import TestClient

from deskstation.core.actions import ActionError
from deskstation.hubs import browser as browser_mod
from deskstation.hubs.browser import BrowserHub, ExtensionUrlOpener
from deskstation.integrations.chrome import INVALID_URL_MESSAGE
from deskstation.integrations.launcher import LaunchError
from tests.helpers.extension import connect_extension, next_json
from tests.helpers.opener import RecordingOpener
from tests.helpers.wait import wait_until
from tests.hubs.test_browser import TOKEN, AiohttpClient, base_url, make_app, make_hub

DEMO = "https://demo.atlassian.net/browse/DEMO-101"
SECRET = "SEKRET"


async def _connected(
    aiohttp_client: AiohttpClient,
) -> tuple[BrowserHub, aiohttp.ClientWebSocketResponse, TestClient]:
    hub = make_hub()
    client = await aiohttp_client(make_app(hub))
    ws, _ = await connect_extension(client.session, base_url(client), "chrome", token=TOKEN)
    await wait_until(lambda: hub.connected)
    return hub, ws, client


async def test_disconnected_uses_fallback() -> None:
    hub = make_hub()
    recording = RecordingOpener()
    opener = ExtensionUrlOpener(hub, recording)
    await opener.open(DEMO)
    assert recording.urls == [DEMO]
    assert recording.matches == [None]


async def test_invalid_url_raises_launch_error_without_opening() -> None:
    recording = RecordingOpener()
    opener = ExtensionUrlOpener(make_hub(), recording)
    with pytest.raises(LaunchError, match=INVALID_URL_MESSAGE):
        await opener.open("javascript:alert(1)")
    assert recording.urls == []


async def test_bad_match_raises_value_error() -> None:
    opener = ExtensionUrlOpener(make_hub(), RecordingOpener())
    with pytest.raises(ValueError, match="match musi być adresem"):
        await opener.open(DEMO, match="ftp://x")


async def test_connected_sends_open_or_focus_with_default_match(
    aiohttp_client: AiohttpClient,
) -> None:
    hub, ws, _ = await _connected(aiohttp_client)
    recording = RecordingOpener()
    opener = ExtensionUrlOpener(hub, recording)
    task = asyncio.create_task(opener.open(DEMO))
    cmd = await next_json(ws)
    assert cmd["name"] == "open_or_focus"
    assert cmd["params"] == {"url": DEMO, "match": DEMO}
    await ws.send_json(
        {"v": 1, "type": "cmd_result", "id": cmd["id"], "ok": True, "result": {"created": False}}
    )
    await task
    assert recording.urls == []
    await ws.close()


async def test_connected_passes_explicit_match(aiohttp_client: AiohttpClient) -> None:
    hub, ws, _ = await _connected(aiohttp_client)
    opener = ExtensionUrlOpener(hub, RecordingOpener())
    task = asyncio.create_task(opener.open(DEMO, match="https://www.messenger.com/"))
    cmd = await next_json(ws)
    assert cmd["params"] == {"url": DEMO, "match": "https://www.messenger.com/"}
    await ws.send_json(
        {"v": 1, "type": "cmd_result", "id": cmd["id"], "ok": True, "result": {"created": True}}
    )
    await task
    await ws.close()


async def test_command_failure_maps_to_action_error_without_leaking(
    aiohttp_client: AiohttpClient,
) -> None:
    hub, ws, _ = await _connected(aiohttp_client)
    recording = RecordingOpener()
    opener = ExtensionUrlOpener(hub, recording)
    task = asyncio.create_task(opener.open(DEMO))
    cmd = await next_json(ws)
    await ws.send_json(
        {
            "v": 1,
            "type": "cmd_result",
            "id": cmd["id"],
            "ok": False,
            "error": {"code": "failed", "message": SECRET},
        }
    )
    with pytest.raises(ActionError) as excinfo:
        await task
    assert excinfo.value.code == "failed"
    assert excinfo.value.message == "Chrome: komenda open_or_focus nie powiodła się (failed)"
    assert SECRET not in excinfo.value.message
    assert recording.urls == []
    await ws.close()


async def test_timeout_maps_to_action_error(
    aiohttp_client: AiohttpClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser_mod, "OPEN_TIMEOUT_S", 0.1)
    hub, ws, _ = await _connected(aiohttp_client)
    recording = RecordingOpener()
    opener = ExtensionUrlOpener(hub, recording)
    task = asyncio.create_task(opener.open(DEMO))
    _cmd = await next_json(ws)  # komenda wysłana, brak odpowiedzi
    with pytest.raises(ActionError) as excinfo:
        await task
    assert excinfo.value.code == "timeout"
    assert excinfo.value.message == "Chrome: brak odpowiedzi rozszerzenia w 0.1 s"
    assert recording.urls == []
    await ws.close()


async def test_disconnect_during_command_maps_to_unavailable(
    aiohttp_client: AiohttpClient,
) -> None:
    hub, ws, _ = await _connected(aiohttp_client)
    recording = RecordingOpener()
    opener = ExtensionUrlOpener(hub, recording)
    task = asyncio.create_task(opener.open(DEMO))
    _cmd = await next_json(ws)
    await ws.close()  # rozłączenie w trakcie komendy
    with pytest.raises(ActionError) as excinfo:
        await task
    assert excinfo.value.code == "unavailable"
    assert recording.urls == []
