"""The media module switched off, or without MediaControl: the topic and actions stay off."""

from pathlib import Path

import aiohttp
import pytest

from tests.helpers.fake_dbus import export_desktop
from tests.helpers.wait import wait_until
from tests.test_app import AUTH, NO_BUS, make_daemon, private_bus_platform
from zerknij.app import Daemon
from zerknij.core.topics import TopicStatus

pytestmark = pytest.mark.linux_only

ACTIONS = {"media.play_pause", "media.next", "media.previous"}


def disabled_reason(daemon: Daemon, topic: str) -> str | None:
    state = daemon.store.get(topic)
    assert state is not None
    if state.status != TopicStatus.DISABLED:
        return None
    assert state.error is not None
    return state.error.message


def test_media_switched_off_keeps_the_topic_and_actions_off(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", media={"enabled": False})
    try:
        assert disabled_reason(daemon, "media") == "Wyłączony w config.yaml (enabled: false)"
        assert not ACTIONS & set(daemon.registry.names())
        assert disabled_reason(daemon, "mic") is None
    finally:
        daemon.db.close()


def test_platform_without_media_control_disables_the_topic_and_the_daemon_starts(
    private_bus: str, tmp_path: Path
) -> None:
    daemon = make_daemon(
        private_bus, tmp_path / "state.db", platform=private_bus_platform(private_bus, media=None)
    )
    try:
        assert disabled_reason(daemon, "media") == (
            "Wymaga MediaControl, niedostępne na tej platformie"
        )
        assert not ACTIONS & set(daemon.registry.names())
        assert disabled_reason(daemon, "mic") is None
    finally:
        daemon.db.close()


async def test_media_switched_off_makes_the_art_route_return_404(
    private_bus: str, tmp_path: Path
) -> None:
    await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db", media={"enabled": False})
    await daemon.start()
    try:

        def active() -> bool:
            state = daemon.store.get("session")
            return state is not None and state.data is not None and state.data["state"] == "active"

        await wait_until(active, timeout=3)
        url = f"http://127.0.0.1:{daemon.server.bound_port}/api/v1/media/art"
        async with aiohttp.ClientSession(headers=AUTH) as http, http.get(url) as response:
            assert response.status == 404
    finally:
        await daemon.stop()
