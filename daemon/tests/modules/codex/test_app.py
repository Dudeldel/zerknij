"""The Codex module in the daemon: `codex_usage` over the WebSocket API, hidden while locked."""

import json
from pathlib import Path
from typing import Any

import aiohttp

from tests.helpers.fake_codex import MARKER, fake_codex_command
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.wait import wait_until
from tests.test_app import AUTH, NO_BUS, make_daemon, status, topic_order
from zerknij.core.topics import TopicStatus
from zerknij.modules.codex.config import CodexConfig

SWITCHED_OFF_REASON = "Wyłączony w config.yaml (enabled: false)"


async def receive_snapshot(ws: aiohttp.ClientWebSocketResponse, session_state: str) -> str:
    """Raw text of the first snapshot with the given session state."""
    while True:
        text = await ws.receive_str(timeout=5)
        message: dict[str, Any] = json.loads(text)
        if message["type"] != "snapshot":
            continue
        data = message["topics"]["session"]["data"]
        if data is not None and data["state"] == session_state:
            return text


async def test_usage_over_websocket_and_hidden_while_locked(
    private_bus: str, tmp_path: Path
) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        codex=CodexConfig(codex_command=fake_codex_command("success")),
    )
    await daemon.start()
    try:
        await wait_until(lambda: status(daemon, "codex_usage") == TopicStatus.OK, timeout=5)
        port = daemon.server.bound_port
        async with (
            aiohttp.ClientSession(headers=AUTH) as http,
            http.ws_connect(f"http://127.0.0.1:{port}/api/v1/ws") as ws,
        ):
            hello = await ws.receive_json(timeout=5)
            assert hello["topics"] == topic_order()
            active = json.loads(await receive_snapshot(ws, "active"))["topics"]["codex_usage"]
            assert active["status"] == "ok"
            assert active["data"] == {
                "five_hour": {"used_pct": 12.0, "resets_at": "2026-10-19T16:07:12+02:00"},
                "weekly": {"used_pct": 0.0, "resets_at": "2026-10-26T11:47:12+01:00"},
            }

            desktop.session.set_locked(True)
            locked_text = await receive_snapshot(ws, "locked")
            locked = json.loads(locked_text)["topics"]["codex_usage"]
            assert locked["status"] == "redacted"
            assert locked["data"] is None
            assert MARKER not in locked_text
    finally:
        await daemon.stop()
        desktop.bus.disconnect()


def test_without_section_the_topic_is_disabled(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        state = daemon.store.get("codex_usage")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error.message == "Brak sekcji codex w config.yaml"
    finally:
        daemon.db.close()


def test_switched_off_the_topic_has_the_loader_reason(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", codex={"enabled": False})
    try:
        state = daemon.store.get("codex_usage")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error.message == SWITCHED_OFF_REASON
    finally:
        daemon.db.close()
