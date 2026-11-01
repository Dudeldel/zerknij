"""`doctor`: the `sekrety` item (spec §4.3) without file fragments in the message."""

import shutil
from pathlib import Path

import pytest

from tests.helpers.config import make_config
from tests.helpers.doctor_lines import line, names
from tests.helpers.platform import windows_session_unreadable
from zerknij import doctor
from zerknij.config import Config
from zerknij.doctor import check_secrets, run_checks
from zerknij.modules.atlassian import ATLASSIAN_SECTION
from zerknij.modules.atlassian.config import JiraConfig
from zerknij.platform import private_files
from zerknij.secrets import Secrets

NO_SYSTEM_BUS = "unix:path=/nonexistent/zerknij-doctor-system-bus"
NO_SESSION_BUS = "unix:path=/nonexistent/zerknij-doctor-session-bus"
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
    private_files.apply_mode(path, mode)
    return path


@pytest.mark.linux_only  # the octal mode in the detail
def test_valid_file(config_dir: Path) -> None:
    text = (
        f"jira:\n  email: {EMAIL}\n  api_token: test-token-a1b2c3d4\n"
        f"bitbucket:\n  email: {EMAIL}\n  api_token: test-token-e5f6g7h8\n"
    )
    path = write_secrets(config_dir, text)
    check, secrets = check_secrets(JIRA)
    assert line(check) == f"✔ sekrety: {path} (0600, sekcje: atlassian.jira, atlassian.bitbucket)"
    assert secrets is not None
    atlassian = secrets.section(ATLASSIAN_SECTION)
    assert atlassian is not None and atlassian.bitbucket is not None


def test_missing_file_not_needed(config_dir: Path) -> None:
    check, secrets = check_secrets(Config())
    path = config_dir / "secrets.yaml"
    assert line(check) == (
        f"✔ sekrety: brak {path} (niepotrzebny: żadna sekcja config.yaml go nie wymaga)"
    )
    assert secrets == Secrets()
    assert not path.exists()


@pytest.mark.linux_only  # Linux mode in the message; Windows: test_private_files_windows.py
def test_group_readable_file(config_dir: Path) -> None:
    path = write_secrets(config_dir, f"jira:\n  email: {EMAIL}\n  api_token: {SECRET}\n", 0o644)
    check, secrets = check_secrets(Config())
    assert line(check) == f"✘ sekrety: {path} ma uprawnienia 644; wymagane 600 (chmod 600 {path})"
    assert secrets is None


def test_unreadable_file(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = write_secrets(config_dir, "")

    def unreadable(_path: Path, _config: Config) -> Secrets:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(doctor, "load_secrets", unreadable)
    check, secrets = check_secrets(Config())
    assert line(check) == f"✘ sekrety: {path}: nie można odczytać pliku (Permission denied)"
    assert secrets is None


def test_missing_file_with_jira(config_dir: Path) -> None:
    check, _ = check_secrets(JIRA)
    assert not check.ok
    assert "wymaga go sekcja atlassian.jira w config.yaml" in line(check)


def test_broken_config_skips_check(config_dir: Path) -> None:
    check, secrets = check_secrets(None)
    assert (line(check), secrets) == ("✘ sekrety: pominięto: błąd config.yaml", None)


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
    assert "secrets.yaml: " in line(check)
    assert SECRET not in line(check)


async def test_run_checks_lists_secrets_after_token(
    monkeypatch: pytest.MonkeyPatch, config_dir: Path, tmp_path: Path
) -> None:
    (config_dir / "config.yaml").write_text("", encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", NO_SYSTEM_BUS)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    windows_session_unreadable(monkeypatch)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    checks = await run_checks()
    assert names(checks)[:3] == ["config", "token API", "sekrety"]
    assert checks[2].ok
