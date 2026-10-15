"""`doctor`: the `sekrety` item (spec §4.3) without file fragments in the message."""

import shutil
from pathlib import Path

import httpx
import pytest
import respx

from tests.helpers.config import make_config
from tests.sources.test_weather import forecast
from tests.test_doctor import NO_SESSION_BUS, NO_SYSTEM_BUS
from zerknij import __version__
from zerknij.config import ATLASSIAN_SECTION, Config, JiraConfig, WeatherConfig
from zerknij.doctor import check_secrets, check_weather, run_checks
from zerknij.integrations.openmeteo import FORECAST_URL
from zerknij.secrets import Secrets

EMAIL = "ktos@example.invalid"
SECRET = "test-token-SEKRET"
JIRA = make_config(jira=JiraConfig(site="https://demo.atlassian.net", statuses=["Draft"]))


@pytest.fixture
def config_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "config"
    path.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(path))
    return path


def write_secrets(config_dir: Path, text: str, mode: int = 0o600) -> Path:
    path = config_dir / "secrets.yaml"
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def test_valid_file(config_dir: Path) -> None:
    text = (
        f"jira:\n  email: {EMAIL}\n  api_token: test-token-a1b2c3d4\n"
        f"bitbucket:\n  email: {EMAIL}\n  api_token: test-token-e5f6g7h8\n"
    )
    path = write_secrets(config_dir, text)
    check, secrets = check_secrets(JIRA)
    assert (check.name, check.ok) == ("sekrety", True)
    assert check.detail == f"{path} (0600, sekcje: atlassian.jira, atlassian.bitbucket)"
    assert secrets is not None
    atlassian = secrets.section(ATLASSIAN_SECTION)
    assert atlassian is not None and atlassian.bitbucket is not None


def test_missing_file_not_needed(config_dir: Path) -> None:
    check, secrets = check_secrets(Config())
    path = config_dir / "secrets.yaml"
    assert check.ok
    assert check.detail == f"brak {path} (niepotrzebny: żadna sekcja config.yaml go nie wymaga)"
    assert secrets == Secrets()
    assert not path.exists()


def test_group_readable_file(config_dir: Path) -> None:
    path = write_secrets(config_dir, f"jira:\n  email: {EMAIL}\n  api_token: {SECRET}\n", 0o644)
    check, secrets = check_secrets(Config())
    assert not check.ok
    assert check.detail == f"{path} ma uprawnienia 644; wymagane 600 (chmod 600 {path})"
    assert secrets is None


def test_missing_file_with_jira(config_dir: Path) -> None:
    check, _ = check_secrets(JIRA)
    assert not check.ok
    assert "wymaga go sekcja atlassian.jira w config.yaml" in check.detail


def test_broken_config_skips_check(config_dir: Path) -> None:
    check, secrets = check_secrets(None)
    assert (check.ok, check.detail, secrets) == (False, "pominięto: błąd config.yaml", None)


@pytest.mark.parametrize(
    "text",
    [
        f"jira:\n  email: {EMAIL}\n  api_token: {SECRET}: [\n",
        f"jira:\n  email: {EMAIL}\n  api_token: [{SECRET}]\n",
    ],
    ids=["yaml", "walidacja"],
)
def test_broken_file_detail_has_no_secret(config_dir: Path, text: str) -> None:
    write_secrets(config_dir, text)
    check, _ = check_secrets(JIRA)
    assert not check.ok
    assert "secrets.yaml: " in check.detail
    assert SECRET not in check.detail


async def test_run_checks_lists_secrets_after_token(
    monkeypatch: pytest.MonkeyPatch, config_dir: Path, tmp_path: Path
) -> None:
    (config_dir / "config.yaml").write_text("", encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", NO_SYSTEM_BUS)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    checks = await run_checks()
    names = [check.name for check in checks]
    assert names[:3] == ["config", "token API", "sekrety"]
    assert checks[2].ok


async def test_check_weather_uses_integration_http_client(respx_mock: respx.MockRouter) -> None:
    """Weather in `doctor` goes through `make_http_client` (daemon User-Agent, timeouts)."""
    route = respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    check = await check_weather(make_config(weather=WeatherConfig(latitude=52.23, longitude=21.01)))
    assert check.ok
    assert route.calls.last.request.headers["User-Agent"] == f"zerknij/{__version__}"
