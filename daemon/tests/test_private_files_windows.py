"""Owner-only files at their call sites on Windows: secrets, the API token, the state database,
the display start file and the Google token. Real ACLs of files in `tmp_path`.
"""

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

import pytest
import win32api

from tests.helpers.config import make_config
from zerknij.api.auth import TokenFileError, ensure_api_token, read_api_token
from zerknij.config import UiConfig
from zerknij.core.db import Database
from zerknij.modules.atlassian.config import JiraConfig
from zerknij.modules.google.auth import GoogleTokenError, read_token_file, write_token_file
from zerknij.platform import private_files
from zerknij.platform.launcher import AppLauncher
from zerknij.secrets import SecretsError, load_secrets
from zerknij.ui_launch import UI_START_FILE, open_ui

pytestmark = pytest.mark.windows_only

SHARED = "z dostępem dla innych (ACL)"
REQUIRED = "tylko dla właściciela"
JIRA_TOKEN = "test-token-abcdef123"
SECRETS = f"jira:\n  email: ktos@example.invalid\n  api_token: {JIRA_TOKEN}\n"
CONFIG = make_config(jira=JiraConfig(site="https://demo.atlassian.net", statuses=["Draft"]))
TOKEN_INFO = {
    "token": "ya29.syntetyczny-access",
    "refresh_token": "1//syntetyczny-refresh",
    "token_uri": "https://oauth2.googleapis.com/token",
    "client_id": "123-abc.apps.googleusercontent.com",
    "client_secret": "syntetyczny-sekret",
    "scopes": ["openid"],
    "email": "a@example.com",
    "sub": "1234567890",
}


def icacls(path: Path) -> str:
    user = win32api.GetUserNameEx(win32api.NameSamCompatible)
    return f'icacls "{path}" /inheritance:r /grant:r "{user}:F"'


def test_secrets_with_inherited_acl_rejected_with_icacls_hint(tmp_path: Path) -> None:
    path = tmp_path / "secrets.yaml"
    path.write_text(SECRETS, encoding="utf-8")
    with pytest.raises(SecretsError) as info:
        load_secrets(path, CONFIG)
    assert (
        str(info.value) == f"{path} ma uprawnienia {SHARED}; wymagane {REQUIRED} ({icacls(path)})"
    )
    assert JIRA_TOKEN not in str(info.value)


def test_restricted_secrets_load(tmp_path: Path) -> None:
    path = tmp_path / "secrets.yaml"
    path.write_text(SECRETS, encoding="utf-8")
    private_files.restrict(path)
    secrets = load_secrets(path, CONFIG)
    assert secrets.sections


def test_new_api_token_is_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "zerknij" / "api_token"
    token = ensure_api_token(path)
    assert private_files.is_private(path) is True
    assert read_api_token(path) == token


def test_token_with_inherited_acl_rejected(tmp_path: Path) -> None:
    path = tmp_path / "api_token"
    path.write_text("t" * 40 + "\n", encoding="ascii")
    with pytest.raises(TokenFileError) as info:
        read_api_token(path)
    assert (
        str(info.value) == f"{path} ma uprawnienia {SHARED}; wymagane {REQUIRED} ({icacls(path)})"
    )
    with pytest.raises(TokenFileError):
        ensure_api_token(path)  # an exposed token is not replaced quietly


def test_state_db_is_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "state" / "state.db"
    db = Database(path)
    try:
        assert private_files.is_private(path) is True
        # SQLite's companions hold the same data; on Windows they would inherit the directory's ACL.
        for suffix in ("-wal", "-shm"):
            assert private_files.is_private(path.with_name(path.name + suffix)) is True
    finally:
        db.close()
    existing = tmp_path / "existing.db"
    existing.write_bytes(b"")
    assert private_files.is_private(existing) is False
    Database(existing).close()
    assert private_files.is_private(existing) is True


class _Launcher:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        self.calls.append(list(argv))


async def test_ui_start_file_is_owner_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "index.html").write_text("<p>ekran</p>", encoding="utf-8")
    config = make_config(ui=UiConfig(dir=web_dir), browser={"chrome_command": ["chrome"]})
    launcher = _Launcher()
    start = await open_ui(config, "k" * 40, launcher=cast(AppLauncher, launcher))
    assert start == tmp_path / "state" / UI_START_FILE
    assert private_files.is_private(start) is True
    assert "k" * 40 in start.read_text(encoding="utf-8")
    assert len(launcher.calls) == 1
    assert not [name for name in os.listdir(start.parent) if name.endswith(".tmp")]


def test_google_token_write_is_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "google" / "token-work.json"
    write_token_file(path, TOKEN_INFO)
    assert private_files.is_private(path) is True
    assert read_token_file(path) == TOKEN_INFO
    exposed = tmp_path / "token-other.json"
    exposed.write_bytes(path.read_bytes())
    with pytest.raises(GoogleTokenError) as info:
        read_token_file(exposed)
    assert info.value.problem == "mode"
    assert (
        str(info.value) == f"plik tokenu ma za szerokie uprawnienia ({SHARED}, wymagane {REQUIRED})"
    )
    assert "syntetyczny" not in str(info.value)
