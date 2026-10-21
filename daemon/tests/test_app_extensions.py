"""Extension hubs in the daemon: route, `health.extensions`, stop (foundation, task 2)."""

import asyncio
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from structlog.testing import capture_logs

from tests.helpers.extension import RecordingHub, connect_extension
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.wait import wait_until
from tests.test_app import AUTH, TOKEN, make_daemon, receive_until, snapshot_with_session
from zerknij.app import SHUTDOWN_TIMEOUT_S, Daemon
from zerknij.core.clock import SystemClock

pytestmark = pytest.mark.linux_only


def hub() -> RecordingHub:
    return RecordingHub(SystemClock())


def base_url(daemon: Daemon) -> str:
    return f"http://127.0.0.1:{daemon.server.bound_port}"


async def extension_health(
    http: aiohttp.ClientSession, daemon: Daemon, name: str = "test"
) -> dict[str, Any] | None:
    async with http.get(f"{base_url(daemon)}/api/v1/state") as response:
        assert response.status == 200
        body = await response.json()
    health = body["topics"]["health"]
    if health["status"] != "ok":
        return None
    entry: dict[str, Any] | None = health["data"]["extensions"].get(name)
    return entry


async def wait_extension(
    http: aiohttp.ClientSession, daemon: Daemon, *, connected: bool
) -> dict[str, Any]:
    """`health.extensions.test` entry with the given `connected` (within 2 s)."""
    deadline = asyncio.get_running_loop().time() + 2.0
    while True:
        entry = await extension_health(http, daemon)
        if entry is not None and entry["connected"] is connected:
            return entry
        assert asyncio.get_running_loop().time() < deadline, f"health.extensions: {entry}"
        await asyncio.sleep(0.02)


async def test_extension_route_and_health_follow_connection(
    private_bus: str, tmp_path: Path
) -> None:
    await export_desktop(private_bus)
    test_hub = hub()
    daemon = make_daemon(private_bus, tmp_path / "state.db", extension_hubs=[test_hub])
    await daemon.start()
    try:
        assert daemon.extensions["test"] is test_hub
        # Every daemon now also has a `chrome` hub (M4), not connected at startup.
        assert daemon.extensions["chrome"].connected is False
        base = base_url(daemon)
        async with aiohttp.ClientSession(headers=AUTH) as http:
            async with aiohttp.ClientSession() as anonymous:
                refused = await anonymous.get(f"{base}/ext/test")
                assert refused.status == 401
            ws, config = await connect_extension(http, base, "test", token=TOKEN)
            assert config == {"v": 1, "type": "config", "answer": 42}
            entry = await wait_extension(http, daemon, connected=True)
            assert entry["version"] == "0.1.0"
            assert isinstance(entry["since"], str)
            await ws.close()
            entry = await wait_extension(http, daemon, connected=False)
            assert entry["version"] == "0.1.0"
    finally:
        await daemon.stop()


async def test_health_keeps_extensions_while_locked(private_bus: str, tmp_path: Path) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    test_hub = hub()
    daemon = make_daemon(private_bus, tmp_path / "state.db", extension_hubs=[test_hub])
    await daemon.start()
    try:
        base = base_url(daemon)
        async with (
            aiohttp.ClientSession(headers=AUTH) as http,
            http.ws_connect(f"{base}/api/v1/ws") as api_ws,
        ):
            await receive_until(api_ws, snapshot_with_session("active"))
            ext_ws, _config = await connect_extension(http, base, "test", token=TOKEN)
            await wait_extension(http, daemon, connected=True)
            desktop.session.set_locked(True)
            await receive_until(api_ws, snapshot_with_session("locked"))
            entry = await wait_extension(http, daemon, connected=True)
            assert entry["version"] == "0.1.0"
            # The extension is still served while locked (spec §6).
            await ext_ws.send_json({"v": 1, "type": "ping"})
            await ext_ws.close()
            await wait_extension(http, daemon, connected=False)
    finally:
        await daemon.stop()
        desktop.bus.disconnect()


async def test_stop_closes_extension_with_going_away_within_budget(
    private_bus: str, tmp_path: Path
) -> None:
    desktop = await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db", extension_hubs=[hub()])
    await daemon.start()
    stopped = False
    try:
        base = base_url(daemon)
        async with (
            aiohttp.ClientSession(headers=AUTH) as http,
            http.ws_connect(f"{base}/api/v1/ws") as api_ws,
        ):
            await receive_until(api_ws, snapshot_with_session("active"))
            ext_ws, _config = await connect_extension(http, base, "test", token=TOKEN)
            await wait_extension(http, daemon, connected=True)
            loop = asyncio.get_running_loop()
            started = loop.time()
            await daemon.stop()
            stopped = True
            assert loop.time() - started < SHUTDOWN_TIMEOUT_S
            closing = await ext_ws.receive(timeout=3)
            assert (closing.type, closing.data) == (aiohttp.WSMsgType.CLOSE, 1001)
            await receive_until(api_ws, snapshot_with_session("logging_out"))
            api_closing = await api_ws.receive(timeout=3)
            assert (api_closing.type, api_closing.data) == (aiohttp.WSMsgType.CLOSE, 4001)
    finally:
        if not stopped:
            await daemon.stop()
        desktop.bus.disconnect()


async def test_stop_fits_budget_when_extension_ignores_close(
    private_bus: str, tmp_path: Path
) -> None:
    desktop = await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db", extension_hubs=[hub()])
    await daemon.start()
    stopped = False
    try:
        base = base_url(daemon)
        async with aiohttp.ClientSession(headers=AUTH) as http:
            # The fake does not read the socket, so it will not answer the close frame.
            _ext_ws, _config = await connect_extension(http, base, "test", token=TOKEN)
            await wait_extension(http, daemon, connected=True)
            loop = asyncio.get_running_loop()
            started = loop.time()
            await daemon.stop()
            stopped = True
            assert loop.time() - started < SHUTDOWN_TIMEOUT_S
    finally:
        if not stopped:
            await daemon.stop()
        desktop.bus.disconnect()


async def test_connection_during_stop_gets_going_away_without_config(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desktop = await export_desktop(private_bus)
    test_hub = hub()
    daemon = make_daemon(private_bus, tmp_path / "state.db", extension_hubs=[test_hub])
    await daemon.start()
    release = asyncio.Event()
    real_stop = daemon.server.stop

    async def slow_stop() -> None:
        # The server still accepts connections while `stop()` is already running.
        await release.wait()
        await real_stop()

    monkeypatch.setattr(daemon.server, "stop", slow_stop)
    stop_task = asyncio.create_task(daemon.stop())
    try:
        await wait_until(lambda: test_hub.closing)
        async with aiohttp.ClientSession(headers=AUTH) as http:
            ws = await http.ws_connect(f"{base_url(daemon)}/ext/test")
            closing = await ws.receive(timeout=2)
            assert (closing.type, closing.data) == (aiohttp.WSMsgType.CLOSE, 1001)
            assert closing.extra == "daemon stopping"
            assert not test_hub.connected_calls
    finally:
        release.set()
        await stop_task
        desktop.bus.disconnect()


async def test_close_failure_is_logged_and_does_not_stop_shutdown(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desktop = await export_desktop(private_bus)
    test_hub = hub()
    daemon = make_daemon(private_bus, tmp_path / "state.db", extension_hubs=[test_hub])
    await daemon.start()

    async def broken_close() -> None:
        raise RuntimeError("SEKRET")

    monkeypatch.setattr(test_hub, "close", broken_close)
    with capture_logs() as logs:
        await daemon.stop()
    desktop.bus.disconnect()
    failed = [entry for entry in logs if entry["event"] == "extension_close_failed"]
    assert len(failed) == 1
    assert failed[0]["error"] == "RuntimeError"
    assert "SEKRET" not in repr(logs)
    assert any(entry["event"] == "daemon_stopped" for entry in logs)


def test_duplicate_hub_name_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="test"):
        make_daemon("unix:path=/nonexistent", tmp_path / "state.db", extension_hubs=[hub(), hub()])
