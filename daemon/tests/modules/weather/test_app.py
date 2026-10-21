"""The weather module in the daemon: source with a section, disabled topic without one."""

import asyncio
from pathlib import Path

import aiohttp
import httpx
import pytest
import respx

from tests.helpers.fake_dbus import export_desktop
from tests.helpers.wait import wait_until
from tests.modules.weather.test_source import forecast
from tests.test_app import AUTH, WEATHER, make_daemon, status
from zerknij import __version__
from zerknij.app import Daemon
from zerknij.core.store import RESTORED
from zerknij.core.topics import TopicStatus
from zerknij.modules.weather.client import FORECAST_URL

pytestmark = pytest.mark.linux_only


async def test_first_client_gets_restored_weather(
    private_bus: str, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    """The `weather` section enables the source on its own HTTP client; after a restart the first
    client gets the last good state as `stale` before the source reads a new one (spec §11)."""
    await export_desktop(private_bus)
    route = respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    first = make_daemon(private_bus, tmp_path / "state.db", weather=WEATHER)
    await first.start()
    try:
        await wait_until(lambda: status(first, "weather") == TopicStatus.OK, timeout=3)
    finally:
        await first.stop()
    assert route.calls.last.request.headers["User-Agent"] == f"zerknij/{__version__}"
    fresh = first.store.get("weather")
    assert fresh is not None

    async def no_answer(_request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()  # Open-Meteo does not answer; `stop()` cancels it
        raise AssertionError("unreachable")

    route.mock(side_effect=no_answer)
    second = make_daemon(private_bus, tmp_path / "state.db", weather=WEATHER)
    await second.start()
    try:
        url = f"http://127.0.0.1:{second.server.bound_port}/api/v1/state"
        async with aiohttp.ClientSession(headers=AUTH) as http, http.get(url) as response:
            body = await response.json()
    finally:
        await second.stop()
    weather = body["topics"]["weather"]
    assert weather["status"] == "stale"
    assert weather["data"] == fresh.data
    assert weather["error"]["message"] == RESTORED


def session_state(daemon: Daemon) -> object:
    state = daemon.store.get("session")
    return None if state is None or state.data is None else state.data["state"]


async def test_unlock_refreshes_weather(
    private_bus: str, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    route = respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    daemon = make_daemon(private_bus, tmp_path / "state.db", weather=WEATHER)
    await daemon.start()
    try:
        await wait_until(lambda: route.call_count == 1, timeout=3)
        desktop.session.set_locked(True)
        await wait_until(lambda: session_state(daemon) == "locked", timeout=3)
        desktop.session.set_locked(False)
        await wait_until(lambda: route.call_count == 2, timeout=3)
    finally:
        await daemon.stop()


def test_without_section_the_topic_is_disabled(private_bus: str, tmp_path: Path) -> None:
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    try:
        state = daemon.store.get("weather")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error.message == "Brak sekcji weather w config.yaml"
    finally:
        daemon.db.close()


def test_switched_off_section_disables_the_topic(private_bus: str, tmp_path: Path) -> None:
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        weather={"enabled": False, "latitude": 1, "longitude": 1},
    )
    try:
        state = daemon.store.get("weather")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error.message == "Wyłączony w config.yaml (enabled: false)"
    finally:
        daemon.db.close()
