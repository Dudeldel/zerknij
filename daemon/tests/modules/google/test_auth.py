import json
import os
import stat
import threading
from pathlib import Path
from typing import Any

import pytest

from tests.helpers.config import make_config
from zerknij.modules.google import auth as google_auth
from zerknij.modules.google.auth import (
    SCOPE_CALENDAR,
    SCOPE_TASKS,
    SCOPES_CHAT,
    SCOPES_IDENTITY,
    TOPIC_SCOPES,
    GoogleTokenError,
    read_token_file,
    required_scopes,
    topics_using,
    write_token_file,
)
from zerknij.modules.google.config import GOOGLE_SECTION
from zerknij.platform import private_files

ACCOUNTS = {"work": {"email": "a@example.com"}, "private": {"email": "b@example.com"}}
DEFAULT_SPLIT = make_config(google={"accounts": ACCOUNTS}, calendar={}, chat={}, tasks={}).section(
    GOOGLE_SECTION
)

TOKEN_INFO: dict[str, Any] = {
    "token": "ya29.syntetyczny-access",
    "refresh_token": "1//syntetyczny-refresh",
    "token_uri": "https://oauth2.googleapis.com/token",
    "client_id": "123-abc.apps.googleusercontent.com",
    "client_secret": "syntetyczny-sekret",
    "scopes": sorted([*SCOPES_IDENTITY, SCOPE_TASKS]),
    "expiry": "2026-10-01T12:00:00Z",
    "email": "b@example.com",
    "sub": "1234567890",
}


def test_scope_constants() -> None:
    assert SCOPE_CALENDAR == "https://www.googleapis.com/auth/calendar.readonly"
    assert SCOPES_CHAT == (
        "https://www.googleapis.com/auth/chat.spaces.readonly",
        "https://www.googleapis.com/auth/chat.messages.readonly",
        "https://www.googleapis.com/auth/chat.users.readstate.readonly",
        "https://www.googleapis.com/auth/chat.memberships.readonly",
        "https://www.googleapis.com/auth/chat.users.spacesettings",
    )
    assert SCOPE_TASKS == "https://www.googleapis.com/auth/tasks"
    assert SCOPES_IDENTITY == ("openid", "https://www.googleapis.com/auth/userinfo.email")
    assert TOPIC_SCOPES == {
        "calendar": (SCOPE_CALENDAR,),
        "chat": SCOPES_CHAT,
        "tasks": (SCOPE_TASKS,),
    }


def test_required_scopes_for_default_split() -> None:
    assert required_scopes(DEFAULT_SPLIT, "work") == (
        "openid",
        "https://www.googleapis.com/auth/userinfo.email",
        "https://www.googleapis.com/auth/calendar.readonly",
        "https://www.googleapis.com/auth/chat.spaces.readonly",
        "https://www.googleapis.com/auth/chat.messages.readonly",
        "https://www.googleapis.com/auth/chat.users.readstate.readonly",
        "https://www.googleapis.com/auth/chat.memberships.readonly",
        "https://www.googleapis.com/auth/chat.users.spacesettings",
    )
    assert required_scopes(DEFAULT_SPLIT, "private") == (
        "openid",
        "https://www.googleapis.com/auth/userinfo.email",
        "https://www.googleapis.com/auth/tasks",
    )
    assert topics_using(DEFAULT_SPLIT, "work") == ["calendar", "chat"]
    assert topics_using(DEFAULT_SPLIT, "private") == ["tasks"]


def test_calendar_on_private_moves_its_scope() -> None:
    config = make_config(
        google={"accounts": ACCOUNTS}, calendar={"account": "private"}, tasks={}
    ).section(GOOGLE_SECTION)
    assert topics_using(config, "private") == ["calendar", "tasks"]
    assert required_scopes(config, "private") == (*SCOPES_IDENTITY, SCOPE_CALENDAR, SCOPE_TASKS)
    assert topics_using(config, "work") == []
    assert required_scopes(config, "work") == SCOPES_IDENTITY


@pytest.mark.linux_only  # file modes; Windows: tests/test_private_files_windows.py
def test_write_creates_0700_dir_and_0600_file(tmp_path: Path) -> None:
    path = tmp_path / "google" / "token-work.json"
    write_token_file(path, TOKEN_INFO)
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text(encoding="utf-8")) == TOKEN_INFO
    assert read_token_file(path) == TOKEN_INFO
    assert os.listdir(path.parent) == ["token-work.json"]


@pytest.mark.linux_only  # directory modes
def test_write_keeps_mode_of_existing_dir(tmp_path: Path) -> None:
    directory = tmp_path / "google"
    directory.mkdir(mode=0o755)
    directory.chmod(0o755)
    write_token_file(directory / "token-work.json", TOKEN_INFO)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o755


@pytest.mark.linux_only  # asserts the file mode too
def test_write_replaces_existing_file(tmp_path: Path) -> None:
    path = tmp_path / "token-work.json"
    write_token_file(path, TOKEN_INFO)
    write_token_file(path, {**TOKEN_INFO, "sub": "999"})
    assert read_token_file(path)["sub"] == "999"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_failed_replace_keeps_old_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "google" / "token-work.json"
    write_token_file(path, TOKEN_INFO)
    before = path.read_bytes()

    def failing_replace(src: Any, dst: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(google_auth.os, "replace", failing_replace)
    with pytest.raises(OSError):
        write_token_file(path, {**TOKEN_INFO, "sub": "999"})
    assert path.read_bytes() == before
    assert os.listdir(path.parent) == ["token-work.json"]


def test_read_missing_file(tmp_path: Path) -> None:
    with pytest.raises(GoogleTokenError) as excinfo:
        read_token_file(tmp_path / "token-work.json")
    assert excinfo.value.problem == "missing"
    assert excinfo.value.mode is None


@pytest.mark.linux_only  # Linux mode in the message
@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o660])
def test_read_rejects_group_or_other_bits(tmp_path: Path, mode: int) -> None:
    path = tmp_path / "token-work.json"
    write_token_file(path, TOKEN_INFO)
    path.chmod(mode)
    with pytest.raises(GoogleTokenError) as excinfo:
        read_token_file(path)
    assert (excinfo.value.problem, excinfo.value.mode) == ("mode", f"{mode:o}")
    assert str(excinfo.value) == f"plik tokenu ma za szerokie uprawnienia ({mode:o}, wymagane 600)"


@pytest.mark.parametrize(
    "key", ["refresh_token", "client_id", "client_secret", "token_uri", "scopes", "email", "sub"]
)
def test_read_requires_keys(tmp_path: Path, key: str) -> None:
    path = tmp_path / "token-work.json"
    write_token_file(path, {k: v for k, v in TOKEN_INFO.items() if k != key})
    with pytest.raises(GoogleTokenError) as excinfo:
        read_token_file(path)
    assert excinfo.value.problem == "invalid"


@pytest.mark.parametrize(
    "content",
    [
        b"{",
        b"[]",
        b"\xff\xfe",
        json.dumps({**TOKEN_INFO, "scopes": "openid"}).encode(),
        json.dumps({**TOKEN_INFO, "refresh_token": ""}).encode(),
        json.dumps({**TOKEN_INFO, "sub": 5}).encode(),
    ],
)
def test_read_rejects_broken_content_without_echoing_it(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "token-work.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    private_files.apply_mode(fd, 0o600)
    os.write(fd, content)
    os.close(fd)
    with pytest.raises(GoogleTokenError) as excinfo:
        read_token_file(path)
    assert excinfo.value.problem == "invalid"
    assert "syntetyczny" not in str(excinfo.value)
    assert excinfo.value.__cause__ is None or "syntetyczny" not in str(excinfo.value.__cause__)


def test_read_directory_is_invalid(tmp_path: Path) -> None:
    path = tmp_path / "token-work.json"
    path.mkdir(mode=0o700)
    with pytest.raises(GoogleTokenError) as excinfo:
        read_token_file(path)
    assert excinfo.value.problem == "invalid"


@pytest.mark.linux_only  # no FIFOs on Windows
def test_read_fifo_is_invalid_without_blocking(tmp_path: Path) -> None:
    path = tmp_path / "token-work.json"
    os.mkfifo(path, 0o600)
    outcome: list[BaseException | None] = []

    def target() -> None:
        try:
            read_token_file(path)
        except BaseException as exc:
            outcome.append(exc)
        else:
            outcome.append(None)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout=5)
    if thread.is_alive():
        # Unblocks the thread so it does not hang until the end of the test session.
        os.close(os.open(path, os.O_WRONLY | os.O_NONBLOCK))
        pytest.fail("read_token_file zablokował się na FIFO")
    assert len(outcome) == 1
    assert isinstance(outcome[0], GoogleTokenError)
    assert outcome[0].problem == "invalid"
