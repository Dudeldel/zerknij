"""Claude Code credentials (spec §7.11): only files in tmp_path, never the real file."""

import json
import os
import stat
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import structlog

from tests.helpers.clock import DEFAULT_START
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.logging_setup import MASK, masker
from zerknij.modules.claude.usage import (
    EXPIRED_MESSAGE,
    ClaudeCredentials,
    ensure_not_expired,
    read_credentials,
)

TOKEN = "sk-ant-oat01-SYNTETYCZNY-0000"
REFRESH = "REFRESH-SYNTETYCZNY"
EXPIRES_MS = 1790864000000
EXPIRES_AT = datetime(2026, 10, 1, 14, 13, 20, tzinfo=UTC)

MISSING = "Brak pliku poświadczeń Claude Code, zaloguj się w Claude Code"
UNREADABLE = "Nieczytelny plik poświadczeń Claude Code"


def valid_document() -> dict[str, Any]:
    return {
        "claudeAiOauth": {
            "accessToken": TOKEN,
            "refreshToken": REFRESH,
            "expiresAt": EXPIRES_MS,
            "scopes": ["user:inference"],
        }
    }


@pytest.fixture(autouse=True)
def clean_masker() -> Iterator[None]:
    masker.clear()
    yield
    masker.clear()


def write(tmp_path: Path, content: str | bytes) -> Path:
    path = tmp_path / ".credentials.json"
    if isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_bytes(content)
    return path


def fail(path: Path) -> SourceFailure:
    with pytest.raises(SourceFailure) as info:
        read_credentials(path, mask=masker.add)
    assert info.value.kind == ErrorKind.AUTH
    return info.value


def test_reads_token_and_expiry(tmp_path: Path) -> None:
    credentials = read_credentials(write(tmp_path, json.dumps(valid_document())), mask=masker.add)
    assert credentials.access_token == TOKEN
    assert credentials.expires_at == EXPIRES_AT
    assert credentials.expires_at > DEFAULT_START
    assert TOKEN not in repr(credentials)
    assert REFRESH not in repr(credentials)


def test_result_has_only_token_and_expiry(tmp_path: Path) -> None:
    credentials = read_credentials(write(tmp_path, json.dumps(valid_document())), mask=masker.add)
    assert credentials == ClaudeCredentials(access_token=TOKEN, expires_at=EXPIRES_AT)


def test_missing_expires_at_gives_none(tmp_path: Path) -> None:
    document = valid_document()
    del document["claudeAiOauth"]["expiresAt"]
    assert (
        read_credentials(write(tmp_path, json.dumps(document)), mask=masker.add).expires_at is None
    )


def test_read_only_file_in_read_only_directory(tmp_path: Path) -> None:
    directory = tmp_path / "claude"
    directory.mkdir()
    path = write(directory, json.dumps(valid_document()))
    path.chmod(0o400)
    directory.chmod(0o500)
    try:
        assert read_credentials(path, mask=masker.add).access_token == TOKEN
    finally:
        directory.chmod(0o700)
        path.chmod(0o600)


def test_file_unchanged_after_reads(tmp_path: Path) -> None:
    path = write(tmp_path, json.dumps(valid_document()))
    before = (path.read_bytes(), path.stat().st_mtime_ns, stat.S_IMODE(path.stat().st_mode))
    for _ in range(3):
        read_credentials(path, mask=masker.add)
    after = (path.read_bytes(), path.stat().st_mtime_ns, stat.S_IMODE(path.stat().st_mode))
    assert after == before


def test_each_read_takes_current_token(tmp_path: Path) -> None:
    path = write(tmp_path, json.dumps(valid_document()))
    assert read_credentials(path, mask=masker.add).access_token == TOKEN
    document = valid_document()
    document["claudeAiOauth"]["accessToken"] = "sk-ant-oat01-NOWY-SYNTETYCZNY-1111"
    path.write_text(json.dumps(document), encoding="utf-8")
    assert (
        read_credentials(path, mask=masker.add).access_token == "sk-ant-oat01-NOWY-SYNTETYCZNY-1111"
    )


def test_missing_file(tmp_path: Path) -> None:
    assert fail(tmp_path / "brak.json").message == MISSING


def test_directory_instead_of_file(tmp_path: Path) -> None:
    path = tmp_path / ".credentials.json"
    path.mkdir()
    # Windows refuses to open a directory as a file with "access denied".
    error = "PermissionError" if sys.platform == "win32" else "IsADirectoryError"
    assert fail(path).message == f"Nie można odczytać pliku poświadczeń Claude Code ({error})"


@pytest.mark.linux_only  # a file mode of 000; Windows has ACLs instead
@pytest.mark.skipif(getattr(os, "geteuid", lambda: -1)() == 0, reason="root czyta plik bez praw")
def test_file_without_permissions(tmp_path: Path) -> None:
    path = write(tmp_path, json.dumps(valid_document()))
    path.chmod(0o000)
    try:
        assert fail(path).message == (
            "Nie można odczytać pliku poświadczeń Claude Code (PermissionError)"
        )
    finally:
        path.chmod(0o600)


@pytest.mark.parametrize(
    "content",
    [
        "",
        "{",
        "[]",
        '{"claudeAiOauth": null}',
        "{}",
        '{"claudeAiOauth": []}',
        b"\xff\xfe nie utf-8",
    ],
)
def test_unreadable_documents(tmp_path: Path, content: str | bytes) -> None:
    assert fail(write(tmp_path, content)).message == UNREADABLE


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("accessToken", 123),
        ("accessToken", ""),
        ("accessToken", None),
        ("accessToken", ["x"]),
        ("accessToken", "sk-ant-SYNTETYCZNY\r\nX: 1"),
        ("accessToken", "sk-ant-ąę-SYNTETYCZNY"),
        ("accessToken", "sk-ant SYNTETYCZNY"),
        ("expiresAt", "jutro"),
        ("expiresAt", True),
        ("expiresAt", False),
        ("expiresAt", {"ms": 1}),
        ("expiresAt", 10**30),
    ],
)
def test_bad_field_types(tmp_path: Path, field: str, value: Any) -> None:
    document = valid_document()
    document["claudeAiOauth"][field] = value
    assert fail(write(tmp_path, json.dumps(document))).message == UNREADABLE


def test_missing_access_token(tmp_path: Path) -> None:
    document = valid_document()
    del document["claudeAiOauth"]["accessToken"]
    assert fail(write(tmp_path, json.dumps(document))).message == UNREADABLE


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_expires_at(tmp_path: Path, constant: str) -> None:
    content = (
        '{"claudeAiOauth": {"accessToken": "%s", "expiresAt": %s}}' % (TOKEN, constant)  # noqa: UP031
    )
    assert fail(write(tmp_path, content)).message == UNREADABLE


# --- Review Focus 5: token never in a message or log --------------------------------------------


def leaky_documents() -> list[str]:
    bad_expiry = valid_document()
    bad_expiry["claudeAiOauth"]["expiresAt"] = f"{TOKEN} {REFRESH}"
    wrong_key = valid_document()
    oauth = wrong_key["claudeAiOauth"]
    oauth["access_token"] = oauth.pop("accessToken")
    truncated = json.dumps(valid_document())[:-3]
    return [json.dumps(bad_expiry), json.dumps(wrong_key), truncated]


@pytest.mark.parametrize("content", leaky_documents())
def test_secrets_not_in_message_or_logs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    path = write(tmp_path, content)
    with structlog.testing.capture_logs() as logs:
        failure = fail(path)
    assert failure.message == UNREADABLE
    captured = capsys.readouterr()
    for text in (failure.message, str(failure), repr(logs), captured.out, captured.err):
        assert TOKEN not in text
        assert REFRESH not in text
    assert logs, "błąd odczytu powinien trafić do logu"


def test_read_error_logged_as_class_name_only(tmp_path: Path) -> None:
    with structlog.testing.capture_logs() as logs:
        fail(tmp_path / "brak.json")
    assert [entry.get("error") for entry in logs] == ["FileNotFoundError"]
    assert "brak.json" not in repr(logs)


def test_read_adds_token_to_masker(tmp_path: Path) -> None:
    assert masker.mask_text(TOKEN) == TOKEN
    read_credentials(write(tmp_path, json.dumps(valid_document())), mask=masker.add)
    assert masker.mask_text(TOKEN) == MASK
    assert masker.mask_text(f"Bearer {TOKEN}") == f"Bearer {MASK}"


def test_failed_read_does_not_touch_masker(tmp_path: Path) -> None:
    document = valid_document()
    document["claudeAiOauth"]["expiresAt"] = "jutro"
    fail(write(tmp_path, json.dumps(document)))
    assert masker.mask_text(TOKEN) == TOKEN


# --- ensure_not_expired ---------------------------------------------------------------------


NOW = DEFAULT_START


def credentials_expiring(expires_at: datetime | None) -> ClaudeCredentials:
    return ClaudeCredentials(access_token=TOKEN, expires_at=expires_at)


def test_expired_one_millisecond_before_now() -> None:
    with pytest.raises(SourceFailure) as info:
        ensure_not_expired(credentials_expiring(NOW - timedelta(milliseconds=1)), NOW)
    assert info.value.kind == ErrorKind.AUTH
    assert info.value.message == EXPIRED_MESSAGE == "Token Claude Code wygasł, uruchom Claude Code"
    assert TOKEN not in str(info.value)


@pytest.mark.parametrize(
    "expires_at", [NOW, NOW + timedelta(milliseconds=1), NOW + timedelta(days=1), None]
)
def test_not_expired(expires_at: datetime | None) -> None:
    ensure_not_expired(credentials_expiring(expires_at), NOW)


def test_expiry_from_file_against_utc_and_local_now(tmp_path: Path) -> None:
    credentials = read_credentials(write(tmp_path, json.dumps(valid_document())), mask=masker.add)
    ensure_not_expired(credentials, EXPIRES_AT.astimezone(NOW.tzinfo))
    with pytest.raises(SourceFailure):
        ensure_not_expired(credentials, EXPIRES_AT + timedelta(milliseconds=1))
