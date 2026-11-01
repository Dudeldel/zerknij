"""`zerknij run` with `secrets.yaml`: exit code 2 on error, secrets to the daemon and masking."""

import base64
from pathlib import Path
from typing import Any

import pytest

from zerknij.cli import main
from zerknij.logging_setup import MASK, SecretMasker
from zerknij.modules.atlassian import ATLASSIAN_SECTION
from zerknij.platform import private_files

EMAIL = "ktos@example.invalid"
JIRA_TOKEN = "test-token-abcdef123"
SECRET = "test-token-SEKRET"
CONFIG = "jira:\n  site: https://demo.atlassian.net\n  statuses: [Draft]\n"


@pytest.fixture
def config_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "config"
    path.mkdir()
    (path / "config.yaml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(path))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    return path


@pytest.fixture
def fake_run(monkeypatch: pytest.MonkeyPatch) -> tuple[list[dict[str, Any]], SecretMasker]:
    """Fake run_daemon and a local masker (no global side effects)."""
    calls: list[dict[str, Any]] = []

    async def run_daemon(config: object, **kwargs: Any) -> None:
        calls.append(kwargs)

    local = SecretMasker()
    monkeypatch.setattr("zerknij.app.run_daemon", run_daemon)
    monkeypatch.setattr("zerknij.cli.configure_logging", lambda level, *, log_file=None: None)
    monkeypatch.setattr("zerknij.cli.masker", local)
    return calls, local


def write_secrets(config_dir: Path, text: str, mode: int = 0o600) -> Path:
    path = config_dir / "secrets.yaml"
    path.write_text(text, encoding="utf-8")
    private_files.apply_mode(path, mode)
    return path


@pytest.mark.linux_only  # Linux mode in the message; Windows: test_private_files_windows.py
def test_group_readable_secrets_exit_2(
    config_dir: Path,
    fake_run: tuple[list[dict[str, Any]], SecretMasker],
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = write_secrets(config_dir, f"jira:\n  email: {EMAIL}\n  api_token: {JIRA_TOKEN}\n", 0o644)
    assert main(["run"]) == 2
    err = capsys.readouterr().err
    assert f"{path} ma uprawnienia 644; wymagane 600" in err
    assert fake_run[0] == []
    assert not (config_dir / "api_token").exists()


def test_missing_secrets_with_jira_exit_2(
    config_dir: Path,
    fake_run: tuple[list[dict[str, Any]], SecretMasker],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["run"]) == 2
    assert "wymaga go sekcja atlassian.jira w config.yaml" in capsys.readouterr().err


@pytest.mark.parametrize(
    "text",
    [
        f"jira:\n  email: {EMAIL}\n  api_token: {SECRET}: [\n",
        f"jira:\n  email: {EMAIL}\n  api_token: [{SECRET}]\n",
    ],
    ids=["yaml", "walidacja"],
)
def test_broken_secrets_message_has_no_secret(
    config_dir: Path,
    fake_run: tuple[list[dict[str, Any]], SecretMasker],
    capsys: pytest.CaptureFixture[str],
    text: str,
) -> None:
    write_secrets(config_dir, text)
    assert main(["run"]) == 2
    out, err = capsys.readouterr()
    assert "secrets.yaml: " in err
    assert SECRET not in err
    assert SECRET not in out


def test_valid_secrets_go_to_daemon_and_masker(
    config_dir: Path, fake_run: tuple[list[dict[str, Any]], SecretMasker]
) -> None:
    write_secrets(config_dir, f"jira:\n  email: {EMAIL}\n  api_token: {JIRA_TOKEN}\n")
    assert main(["run"]) == 0
    calls, local = fake_run
    [kwargs] = calls
    atlassian = kwargs["secrets"].section(ATLASSIAN_SECTION)
    assert atlassian is not None and atlassian.jira is not None
    assert atlassian.jira.email == EMAIL
    assert atlassian.jira.api_token.get_secret_value() == JIRA_TOKEN
    assert local.mask_text(JIRA_TOKEN) == MASK
    assert local.mask_text(EMAIL) == MASK
    assert local.mask_text(base64.b64encode(f"{EMAIL}:{JIRA_TOKEN}".encode()).decode()) == MASK
    assert local.mask_text(kwargs["token"]) == MASK
    assert set(kwargs) == {"token", "secrets", "db_path", "state_dir"}
