"""The `media` topic and `media.*` actions in the daemon (M7, task 2)."""

from pathlib import Path

import aiohttp
import pytest

from tests.helpers.fake_dbus import export_desktop
from tests.helpers.fake_mpris import ExportPlayer, track_metadata
from tests.helpers.wait import wait_until
from tests.test_app import AUTH, NO_BUS, make_daemon, receive_until, snapshot_with_session, status
from zerknij.api.schema import TOPIC_MODELS
from zerknij.core.topics import TopicStatus
from zerknij.modules.media.config import MediaConfig
from zerknij.modules.media.source import MediaData

pytestmark = pytest.mark.linux_only


def test_topic_after_mail_before_health_and_actions_registered(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        names = daemon.store.names()
        assert names.index("mail") < names.index("media") < names.index("health")
        assert {"media.play_pause", "media.next", "media.previous"} <= set(daemon.registry.names())
        assert daemon.module("media").sources[0].topic == "media"
    finally:
        daemon.db.close()


def test_schema_has_media_model() -> None:
    assert TOPIC_MODELS["media"] is MediaData


async def test_daemon_serves_media_and_redacts_it_when_locked(
    private_bus: str, tmp_path: Path, players: ExportPlayer
) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    handle = await players(status="Playing", metadata=track_metadata())
    daemon = make_daemon(private_bus, tmp_path / "state.db", media=MediaConfig(player="testplayer"))
    await daemon.start()
    try:
        base = f"http://127.0.0.1:{daemon.server.bound_port}"
        async with aiohttp.ClientSession(headers=AUTH) as http:
            await wait_until(lambda: status(daemon, "media") == TopicStatus.OK, timeout=2.0)
            await wait_until(
                lambda: (
                    (s := daemon.store.get("media")) is not None
                    and s.data is not None
                    and bool(s.data["available"])
                )
            )
            async with http.get(f"{base}/api/v1/state") as response:
                body = await response.json()
            assert body["topics"]["media"]["data"]["available"] is True
            assert body["topics"]["media"]["data"]["title"] == "Tytuł"
            async with http.ws_connect(f"{base}/api/v1/ws") as ws:
                hello = await ws.receive_json(timeout=3)
                topics = hello["topics"]
                assert topics.index("mail") < topics.index("media") < topics.index("health")
                await receive_until(ws, snapshot_with_session("active"))
                desktop.session.set_locked(True)
                locked = await receive_until(ws, snapshot_with_session("locked"))
                assert locked["topics"]["media"]["status"] == "redacted"
                assert locked["topics"]["media"]["data"] is None
        assert handle.player.calls == []
    finally:
        await daemon.stop()
