"""The Codex module in the daemon: `codex_usage` over the WebSocket API, hidden while locked."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from tests.helpers.fake_codex import MARKER, fake_codex_command
from tests.helpers.fake_codex_daemon import FakeCodexDaemon, short_codex_home
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.wait import wait_until
from tests.test_app import (
    AUTH,
    NO_BUS,
    make_daemon,
    snapshot_with_session,
    status,
    topic_order,
)
from zerknij.app import Daemon
from zerknij.core.topics import TopicStatus
from zerknij.modules.codex.config import CodexConfig

pytestmark = pytest.mark.linux_only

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
        for topic in ("codex_sessions", "codex_usage"):
            state = daemon.store.get(topic)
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


# --- codex_sessions from POST /hooks/codex ------------------------------------------------------


def codex_daemon(private_bus: str, db_path: Path) -> Daemon:
    return make_daemon(
        private_bus, db_path, codex=CodexConfig(codex_command=fake_codex_command("success"))
    )


async def post_hook(
    http: aiohttp.ClientSession, base: str, event: str, cwd: Path, session_id: str = "s1"
) -> None:
    body = {
        "session_id": session_id,
        "turn_id": "t1",
        "transcript_path": f"/home/u/.codex/sessions/{MARKER}.jsonl",
        "cwd": str(cwd),
        "model": MARKER,
        "hook_event_name": event,
        "prompt": MARKER,
        "last_assistant_message": MARKER,
    }
    async with http.post(f"{base}/hooks/codex", json=body) as response:
        assert response.status == 204


def is_event(kind: str) -> Callable[[dict[str, Any]], bool]:
    def predicate(message: dict[str, Any]) -> bool:
        return message["type"] == "event" and message["kind"] == kind

    return predicate


def sessions_topic(message: dict[str, Any]) -> bool:
    return message["type"] == "topic" and message["name"] == "codex_sessions"


async def test_hooks_reach_ws_client_through_the_privacy_gate(
    private_bus: str, tmp_path: Path
) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    project = tmp_path / "projekt"
    (project / ".git").mkdir(parents=True)
    daemon = codex_daemon(private_bus, tmp_path / "state.db")
    await daemon.start()
    received: list[str] = []
    try:
        base = f"http://127.0.0.1:{daemon.server.bound_port}"
        async with (
            aiohttp.ClientSession(headers=AUTH) as http,
            http.ws_connect(f"{base}/api/v1/ws") as ws,
        ):

            async def until(predicate: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
                while True:
                    text = await ws.receive_str(timeout=5)
                    received.append(text)
                    message: dict[str, Any] = json.loads(text)
                    if predicate(message):
                        return message

            await until(snapshot_with_session("active"))
            await post_hook(http, base, "SessionStart", project)
            await post_hook(http, base, "UserPromptSubmit", project)
            await post_hook(http, base, "PermissionRequest", project)
            needs = await until(is_event("codex.needs_input"))
            assert needs["data"] == {"session_id": "s1", "project": "projekt"}
            await post_hook(http, base, "Stop", project)
            finished = await until(is_event("codex.finished"))
            assert finished["data"] == {"session_id": "s1", "project": "projekt"}
            state = daemon.store.get("codex_sessions")
            assert state is not None and state.data is not None
            [session] = state.data["sessions"]
            assert (session["id"], session["project"], session["state"]) == (
                "s1",
                "projekt",
                "done",
            )

            desktop.session.set_locked(True)
            await until(snapshot_with_session("locked"))
            await post_hook(http, base, "UserPromptSubmit", project)
            await post_hook(http, base, "PermissionRequest", project)
            topics: list[dict[str, Any]] = []

            def topic_then_needs_input(message: dict[str, Any]) -> bool:
                if sessions_topic(message):
                    topics.append(message["state"])
                return is_event("codex.needs_input")(message)

            locked_needs = await until(topic_then_needs_input)
            assert locked_needs["data"] == {}
            assert topics[-1]["status"] == "redacted"
            assert topics[-1]["data"] == {"count": 1}
    finally:
        await daemon.stop()
        desktop.bus.disconnect()
    assert all(MARKER not in text for text in received)
    assert all("/projekt" not in text for text in received)  # no cwd in the topic


async def test_sessions_survive_a_daemon_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "state.db"
    project = tmp_path / "projekt"
    (project / ".git").mkdir(parents=True)
    first = codex_daemon(NO_BUS, db_path)
    await first.start()
    try:
        base = f"http://127.0.0.1:{first.server.bound_port}"
        async with aiohttp.ClientSession(headers=AUTH) as http:
            await post_hook(http, base, "UserPromptSubmit", project)
    finally:
        await first.stop()

    second = codex_daemon(NO_BUS, db_path)
    try:
        second.store.restore()  # as `start` does before the sources run
        restored = second.store.get("codex_sessions")
        assert restored is not None and restored.status == TopicStatus.STALE
        assert restored.data is not None
        assert [s["id"] for s in restored.data["sessions"]] == ["s1"]
        await second.start()
        await wait_until(lambda: status(second, "codex_sessions") == TopicStatus.OK, timeout=5)
        state = second.store.get("codex_sessions")
        assert state is not None and state.data is not None
        assert [(s["id"], s["project"], s["state"]) for s in state.data["sessions"]] == [
            ("s1", "projekt", "working")
        ]
    finally:
        await second.stop()
    assert MARKER.encode() not in db_path.read_bytes()


# --- needs input from the Codex daemon (task D4) ------------------------------------------------

THREAD = "00000000-0000-7000-8000-000000000001"


async def test_codex_daemon_question_reaches_ws_client(private_bus: str, tmp_path: Path) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    project = tmp_path / "projekt"
    (project / ".git").mkdir(parents=True)
    received: list[dict[str, Any]] = []
    with short_codex_home() as home:
        async with FakeCodexDaemon(home) as fake:
            daemon = make_daemon(
                private_bus,
                tmp_path / "state.db",
                codex=CodexConfig(codex_command=fake_codex_command("success"), codex_home=home),
            )
            await daemon.start()
            try:
                base = f"http://127.0.0.1:{daemon.server.bound_port}"
                async with (
                    aiohttp.ClientSession(headers=AUTH) as http,
                    http.ws_connect(f"{base}/api/v1/ws") as ws,
                ):

                    async def until(
                        predicate: Callable[[dict[str, Any]], bool],
                    ) -> dict[str, Any]:
                        while True:
                            message: dict[str, Any] = json.loads(await ws.receive_str(timeout=5))
                            received.append(message)
                            if predicate(message):
                                return message

                    def session_state(state: str) -> Callable[[dict[str, Any]], bool]:
                        def predicate(message: dict[str, Any]) -> bool:
                            if not sessions_topic(message):
                                return False
                            sessions = message["state"]["data"]["sessions"]
                            return [s["state"] for s in sessions] == [state]

                        return predicate

                    await until(snapshot_with_session("active"))
                    await fake.wait_connected()
                    await post_hook(http, base, "UserPromptSubmit", project, session_id=THREAD)
                    await until(session_state("working"))
                    await fake.status(THREAD, "active", ["waitingOnUserInput"])
                    waiting = await until(session_state("waiting_input"))
                    assert waiting["state"]["data"]["sessions"][0]["project"] == "projekt"
                    await fake.status(THREAD, "active", ["waitingOnApproval"])
                    await post_hook(http, base, "PermissionRequest", project, session_id=THREAD)
                    await fake.status(THREAD, "active", [])
                    await until(session_state("working"))
            finally:
                await daemon.stop()
                desktop.bus.disconnect()
    needs_input = [m for m in received if is_event("codex.needs_input")(m)]
    assert [m["data"] for m in needs_input] == [{"session_id": THREAD, "project": "projekt"}]
    state = daemon.store.get("codex_sessions")
    assert state is not None and state.status == TopicStatus.OK
