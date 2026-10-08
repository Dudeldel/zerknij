"""Cały daemon z atrapą rozszerzenia Chrome przy blokadzie: messengers, meet.join, akcje (M4).

Prywatność (§6, §12): po blokadzie snapshot i zdarzenia nie niosą tytułów kart, adresów kart
ani kodu spotkania; akcje dostają `locked` bez komendy do rozszerzenia.
"""

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from deskstation import app
from deskstation.core.topics import TopicStatus
from deskstation.sources import messengers
from deskstation.sources.calendar import CalendarData, CalendarEvent
from tests.helpers.extension import connect_extension, next_json
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.opener import RecordingOpener
from tests.helpers.wait import wait_until
from tests.test_app import (
    AUTH,
    GOOGLE_EMAIL,
    SHUTDOWN_TIMEOUT_S,
    TOKEN,
    google_config_dir,  # noqa: F401  (fixture: katalog configu bez tokenów Google)
    google_sections,
    make_daemon,
    receive_until,
    snapshot_with_session,
    status,
)
from tests.test_app_atlassian import post_action

SECRET = "SEKRET"
FB_TAB = "https://www.facebook.com/messages/e2ee/t/1"
WA_URL = "https://web.whatsapp.com/"
MEET_URL = "https://meet.google.com/abc-defg-hij"
MEET_JOIN_URL = f"{MEET_URL}?authuser={GOOGLE_EMAIL}"


def calendar_data(daemon: app.Daemon) -> CalendarData:
    now = daemon.clock.now()
    event = CalendarEvent(
        id="e1",
        title=f"{SECRET} spotkanie",
        start=now,
        end=now + timedelta(minutes=30),
        meet_url=MEET_URL,
        organizer=None,
        my_response="accepted",
        ongoing=True,
    )
    return CalendarData(events=[event], next_id="e1")


def tabs_frame(messenger_title: str) -> dict[str, Any]:
    def tab(n: int, url: str, title: str) -> dict[str, Any]:
        return {
            "id": n,
            "window_id": 1,
            "url": url,
            "title": title,
            "active": False,
            "group_id": -1,
        }

    return {
        "v": 1,
        "type": "tabs",
        "tabs": [
            tab(1, FB_TAB, messenger_title),
            tab(2, WA_URL, "(2) WhatsApp"),
            tab(3, f"https://example.com/{SECRET}", SECRET),
        ],
    }


def chrome_connected(daemon: app.Daemon) -> bool | None:
    """`health.data.extensions.chrome.connected` w store (temat `health` jest okresowy)."""
    state = daemon.store.get("health")
    data = state.data if state is not None else None
    if not isinstance(data, dict):
        return None
    chrome = data.get("extensions", {}).get("chrome")
    return chrome.get("connected") if isinstance(chrome, dict) else None


async def get_state(http: aiohttp.ClientSession, port: int) -> dict[str, Any]:
    async with http.get(f"http://127.0.0.1:{port}/api/v1/state") as response:
        body: dict[str, Any] = await response.json()
        return body["topics"]


async def answer(ws: aiohttp.ClientWebSocketResponse, cmd: dict[str, Any], result: Any) -> None:
    await ws.send_json(
        {"v": 1, "type": "cmd_result", "id": cmd["id"], "ok": True, "result": result}
    )


async def receive_event(ws: aiohttp.ClientWebSocketResponse, kind: str, texts: list[str]) -> Any:
    """Następne zdarzenie `kind` z WS klienta; surowy tekst każdej ramki trafia do `texts`."""
    while True:
        text = await ws.receive_str(timeout=3)
        texts.append(text)
        message = json.loads(text)
        if message["type"] == "event" and message["kind"] == kind:
            return message


@pytest.mark.usefixtures("google_config_dir")
async def test_chrome_extension_with_lock_unlock_and_stop(
    private_bus: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(messengers, "SETTLE_S", 0.05)
    opener = RecordingOpener()
    # Akcje dostają opener przy rejestracji, więc podmiana musi poprzedzić utworzenie Daemon.
    monkeypatch.setattr(app, "ChromeOpener", lambda *_args, **_kwargs: opener)
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    daemon = make_daemon(private_bus, tmp_path / "state.db", **google_sections())
    await daemon.start()
    stopped = False
    try:
        daemon.store.publish("calendar", calendar_data(daemon))
        port = daemon.server.bound_port
        base = f"http://127.0.0.1:{port}"
        async with (
            aiohttp.ClientSession(headers=AUTH) as http,
            http.ws_connect(f"{base}/api/v1/ws") as api,
        ):
            await receive_until(api, snapshot_with_session("active"))
            await wait_until(daemon.hub.active, 3)
            ext, config = await connect_extension(http, base, "chrome", token=TOKEN)
            assert set(config) >= {"watch", "meet"}
            await ext.send_json(tabs_frame(f"(3) {SECRET}"))

            await wait_until(lambda: status(daemon, "messengers") == TopicStatus.OK, 2)
            await wait_until(lambda: chrome_connected(daemon) is True, 3)
            topics = await get_state(http, port)
            assert topics["messengers"]["data"] == {
                "messenger": {"unread": 3, "open": True},
                "whatsapp": {"unread": 2, "open": True},
            }
            assert topics["health"]["data"]["extensions"]["chrome"]["connected"] is True

            # messengers.open przez rozszerzenie
            task = asyncio.create_task(
                post_action(http, port, "messengers.open", {"app": "whatsapp"})
            )
            cmd = await next_json(ext)
            assert (cmd["name"], cmd["params"]) == (
                "open_or_focus",
                {"url": WA_URL, "match": WA_URL},
            )
            await answer(ext, cmd, {"created": False})
            status_code, body = await task
            assert (status_code, body["result"]) == (200, {})

            # meet.join z auto-dołączeniem i wynik porażki z rozszerzenia
            task = asyncio.create_task(post_action(http, port, "meet.join", {"event_id": "e1"}))
            cmd = await next_json(ext)
            assert (cmd["name"], cmd["params"]) == ("meet_join", {"url": MEET_JOIN_URL})
            await answer(ext, cmd, {"autojoin": True})
            status_code, body = await task
            assert (status_code, body["result"]) == (200, {"autojoin": True})
            failed = {"path": "/abc-defg-hij", "reason": "no_join_button"}
            await ext.send_json(
                {"v": 1, "type": "event", "kind": "meet_autojoin_failed", "data": failed}
            )
            event = await receive_event(api, "meet.autojoin_failed", [])
            assert event["data"] == {"event_id": "e1", "reason": "no_join_button"}

            # drugie meet.join sprzed blokady: jego wynik przyjdzie już przy blokadzie
            task = asyncio.create_task(post_action(http, port, "meet.join", {"event_id": "e1"}))
            cmd = await next_json(ext)
            await answer(ext, cmd, {"autojoin": True})
            assert (await task)[0] == 200

            # blokada
            desktop.session.set_locked(True)
            texts: list[str] = []
            while True:
                text = await api.receive_str(timeout=3)
                texts.append(text)
                if snapshot_with_session("locked")(json.loads(text)):
                    locked = json.loads(text)["topics"]
                    break
            assert locked["messengers"]["status"] == "redacted"
            assert locked["messengers"]["data"] == {"count": 5}
            status_code, body = await post_action(
                http, port, "messengers.open", {"app": "messenger"}
            )
            assert status_code == 423 and body["error"]["code"] == "locked"

            await asyncio.sleep(0.1)  # po rozgrzewce (SETTLE_S = 0,05 s)
            await ext.send_json(tabs_frame(f"(4) {SECRET}"))
            new_item = await receive_event(api, "new_item", texts)
            assert new_item["data"] == {"topic": "messengers", "count": 1}
            await ext.send_json(
                {"v": 1, "type": "event", "kind": "meet_autojoin_failed", "data": failed}
            )
            event = await receive_event(api, "meet.autojoin_failed", texts)
            assert event["data"] == {}
            raw = "\n".join(texts)
            for forbidden in (SECRET, "facebook.com/messages/", "abc-defg-hij"):
                assert forbidden not in raw
            with pytest.raises(TimeoutError):
                await ext.receive(timeout=0.2)  # akcja przy blokadzie: żadnej komendy

            # odblokowanie i rozłączenie rozszerzenia
            desktop.session.set_locked(False)
            await receive_until(api, snapshot_with_session("active"))
            await wait_until(daemon.hub.active, 3)
            await ext.close()
            await wait_until(lambda: chrome_connected(daemon) is False, 3)
            topics = await get_state(http, port)
            assert topics["messengers"]["status"] == "stale"
            assert topics["messengers"]["error"]["message"] == "Chrome niepołączony"
            assert topics["health"]["data"]["extensions"]["chrome"]["connected"] is False

            status_code, body = await post_action(
                http, port, "messengers.open", {"app": "whatsapp"}
            )
            assert status_code == 200, body
            assert opener.urls == [WA_URL]
            status_code, body = await post_action(http, port, "meet.join", {"event_id": "e1"})
            assert (status_code, body["result"]) == (200, {"autojoin": False})
            assert opener.urls == [WA_URL, MEET_JOIN_URL]

            # zatrzymanie przy połączonej atrapie
            ext, _ = await connect_extension(http, base, "chrome", token=TOKEN)
            await wait_until(lambda: daemon.browser_hub.connected, 3)
            loop = asyncio.get_running_loop()
            started = loop.time()
            await daemon.stop()
            stopped = True
            assert loop.time() - started < SHUTDOWN_TIMEOUT_S
            closing = await ext.receive(timeout=3)
            assert (closing.type, closing.data) == (aiohttp.WSMsgType.CLOSE, 1001)
    finally:
        if not stopped:
            await daemon.stop()
        desktop.bus.disconnect()
