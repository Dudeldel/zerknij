"""Daemon with the `mic` topic and `mic.*` actions (M7): registration, state, lock."""

from pathlib import Path

import aiohttp
import pytest

from tests.helpers.fake_dbus import export_desktop
from tests.helpers.fake_pactl import install_fake_pactl
from tests.helpers.wait import wait_until
from tests.test_app import AUTH, NO_BUS, make_daemon, receive_until, snapshot_with_session, status
from zerknij.core.topics import TopicStatus

pytestmark = pytest.mark.linux_only


async def test_daemon_publishes_mic_and_runs_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = install_fake_pactl(tmp_path, monkeypatch)
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    assert {"mic.toggle_mute", "mic.set_mute", "session.lock"} <= set(daemon.registry.names())
    await daemon.start()
    try:
        await wait_until(lambda: status(daemon, "mic") == TopicStatus.OK, timeout=3)
        state = daemon.store.get("mic")
        assert state is not None
        assert state.data == {"muted": False, "source": "alsa_input.test"}
        # The action publishes right away, without waiting for a pactl event.
        result = await daemon.registry.invoke("mic.toggle_mute", {}, active=True)
        assert result == {"muted": True}
        state = daemon.store.get("mic")
        assert state is not None
        assert state.data == {"muted": True, "source": "alsa_input.test"}
        assert fake.count("subscribe") == 1
    finally:
        await daemon.stop()


async def test_hello_lists_mic_before_health_and_lock_redacts_it(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_pactl(tmp_path, monkeypatch, muted=True, source="SEKRET-MIC")
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    await daemon.start()
    try:
        url = f"http://127.0.0.1:{daemon.server.bound_port}/api/v1/ws"
        async with aiohttp.ClientSession(headers=AUTH) as http, http.ws_connect(url) as ws:
            hello = await ws.receive_json(timeout=3)
            topics = hello["topics"]
            assert topics.index("mail") < topics.index("mic") < topics.index("health")
            await receive_until(ws, snapshot_with_session("active"))
            await wait_until(lambda: status(daemon, "mic") == TopicStatus.OK, timeout=3)
            desktop.session.set_locked(True)
            locked = await receive_until(ws, snapshot_with_session("locked"))
            assert locked["topics"]["mic"]["status"] == "redacted"
            assert locked["topics"]["mic"]["data"] is None
            assert "SEKRET-MIC" not in str(locked)
    finally:
        await daemon.stop()
        desktop.bus.disconnect()
