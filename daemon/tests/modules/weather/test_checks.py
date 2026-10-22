"""`doctor` line of the weather module."""

import shutil
from pathlib import Path

import httpx
import pytest
import respx

from tests.helpers.config import make_config
from tests.helpers.platform import fake_platform, windows_session_unreadable
from tests.modules.weather.test_source import forecast
from zerknij import __version__
from zerknij.core.checks import Check
from zerknij.doctor import module_checks, run_checks
from zerknij.modules.weather import MODULE
from zerknij.modules.weather.client import FORECAST_URL

NO_SYSTEM_BUS = "unix:path=/nonexistent/zerknij-doctor-system-bus"
NO_SESSION_BUS = "unix:path=/nonexistent/zerknij-doctor-session-bus"
CONFIG = make_config(weather={"latitude": 52.23, "longitude": 21.01})


async def test_check_weather_uses_integration_http_client(respx_mock: respx.MockRouter) -> None:
    """Weather in `doctor` goes through `make_http_client` (daemon User-Agent, timeouts)."""
    route = respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    checks, _ = await module_checks(CONFIG, None, fake_platform(), [MODULE])
    assert checks == [Check("pogoda", True, "15.9 °C, bezchmurnie")]
    assert route.calls.last.request.headers["User-Agent"] == f"zerknij/{__version__}"


async def test_check_weather_failure_gives_the_source_message(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(503, text="SEKRET"))
    checks, _ = await module_checks(CONFIG, None, fake_platform(), [MODULE])
    assert len(checks) == 1
    assert (checks[0].name, checks[0].ok) == ("pogoda", False)
    assert checks[0].detail.startswith("Open-Meteo: ")
    assert "SEKRET" not in checks[0].detail


async def test_without_section_the_module_line_names_it() -> None:
    checks, _ = await module_checks(make_config(), None, fake_platform(), [MODULE])
    assert checks == [Check("moduł weather", True, "Brak sekcji weather w config.yaml")]


async def test_weather_line_follows_lock_detection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    """The weather line comes after lock detection, with the module lines (in registry order)."""
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.yaml").write_text(
        "weather: {latitude: 52.23, longitude: 21.01}\n", encoding="utf-8"
    )
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", NO_SYSTEM_BUS)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    windows_session_unreadable(monkeypatch)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    names = [check.name for check in await run_checks()]
    assert names[:3] == ["config", "token API", "sekrety"]
    lock_lines = [name for name in names if name.startswith("blokada")]
    assert lock_lines  # the platform's own lines (logind and GNOME on Linux, WTS on Windows)
    assert names[3 : 3 + len(lock_lines)] == lock_lines
    assert names.index("pogoda") > 2 + len(lock_lines)
    assert "moduł weather" not in names
