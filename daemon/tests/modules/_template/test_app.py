"""The module template in the daemon: topic over the WebSocket API, counter while locked, action."""

import json
from pathlib import Path
from typing import Any

import aiohttp
import httpx
import pytest
import respx

from tests.helpers.fake_dbus import export_desktop
from tests.helpers.opener import RecordingOpener
from tests.helpers.wait import wait_until
from tests.modules._template.test_source import TOKEN, URL, item, status_body
from tests.test_app import AUTH, NO_BUS, make_daemon, status, topic_order
from zerknij.app import StartupError
from zerknij.core.topics import TopicStatus
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE
from zerknij.modules import browser as browser_module
from zerknij.modules._template.config import ExampleConfig
from zerknij.modules._template.secrets import ExampleSecrets
from zerknij.secrets import Secrets

pytestmark = pytest.mark.linux_only

MODULES = [*BUILTIN_MODULES, TEMPLATE_MODULE]
SECRETS = Secrets(sections={"example": ExampleSecrets(api_token=TOKEN)})
LEAK_MARKER = "SEKRET"


async def receive_snapshot(ws: aiohttp.ClientWebSocketResponse, session_state: str) -> str:
    """Raw text of the first snapshot with the given session state."""
    while True:
        text = await ws.receive_str(timeout=3)
        message: dict[str, Any] = json.loads(text)
        if message["type"] != "snapshot":
            continue
        data = message["topics"]["session"]["data"]
        if data is not None and data["state"] == session_state:
            return text


async def test_topic_counter_while_locked_and_action(
    private_bus: str,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = RecordingOpener()
    # The action gets the opener at registration, so the swap precedes creating the Daemon.
    monkeypatch.setattr(browser_module, "ChromeOpener", lambda *_args, **_kwargs: opener)
    items = [item(1, f"{LEAK_MARKER} 1"), item(2, f"{LEAK_MARKER} 2")]
    respx_mock.get(URL).mock(return_value=httpx.Response(200, json=status_body(*items)))
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        modules=MODULES,
        example=ExampleConfig(),
        secrets=SECRETS,
    )
    await daemon.start()
    try:
        await wait_until(lambda: status(daemon, "example") == TopicStatus.OK, timeout=3)
        port = daemon.server.bound_port
        async with (
            aiohttp.ClientSession(headers=AUTH) as http,
            http.ws_connect(f"http://127.0.0.1:{port}/api/v1/ws") as ws,
        ):
            hello = await ws.receive_json(timeout=3)
            assert "example" in hello["topics"]
            assert hello["topics"] == topic_order(MODULES)
            active_topics = json.loads(await receive_snapshot(ws, "active"))["topics"]
            active = active_topics["example"]
            view = active_topics["view.example.list"]
            assert view["status"] == "ok"
            assert [entry["title"] for entry in view["data"]["items"]] == [
                f"{LEAK_MARKER} 1",
                f"{LEAK_MARKER} 2",
            ]
            assert view["data"]["count"] == 2
            assert active["status"] == "ok"
            assert active["data"]["count"] == 2
            assert [entry["id"] for entry in active["data"]["items"]] == ["item-1", "item-2"]

            desktop.session.set_locked(True)
            locked_text = await receive_snapshot(ws, "locked")
            locked = json.loads(locked_text)["topics"]["example"]
            assert locked["status"] == "redacted"
            assert locked["data"] == {"count": 2}
            locked_view = json.loads(locked_text)["topics"]["view.example.list"]
            assert locked_view == {**locked, "updated_at": locked_view["updated_at"]}
            assert LEAK_MARKER not in locked_text

            desktop.session.set_locked(False)
            await receive_snapshot(ws, "active")
            await wait_until(daemon.hub.active, 3)
            url = f"http://127.0.0.1:{port}/api/v1/actions/example.open"
            async with http.post(url, json={"id": "item-2"}) as response:
                assert response.status == 200, await response.text()
            assert opener.urls == [items[1]["url"]]
    finally:
        await daemon.stop()
        desktop.bus.disconnect()


def test_without_section_the_topic_is_disabled(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", modules=MODULES)
    try:
        state = daemon.store.get("example")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error.message == "Brak sekcji example w config.yaml"
        assert "example.open" not in daemon.registry.names()
    finally:
        daemon.db.close()


def test_without_secrets_the_daemon_does_not_start(tmp_path: Path) -> None:
    with pytest.raises(StartupError) as info:
        make_daemon(NO_BUS, tmp_path / "state.db", modules=MODULES, example=ExampleConfig())
    assert str(info.value) == "Brak sekcji example w secrets.yaml"
