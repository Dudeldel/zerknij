import asyncio
import json
import os
import threading
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import requests
from google.auth.exceptions import RefreshError, TransportError

from tests.helpers.google import (
    CLIENT_SECRET,
    EMAIL,
    MASKING,
    OLD_TOKEN,
    REFRESH_TOKEN,
    FakeRefresh,
    expiry,
    token_info,
)
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.logging_setup import MASK, masker
from zerknij.modules.google.account import GoogleAccount, default_refresh
from zerknij.modules.google.auth import (
    SCOPE_CALENDAR,
    SCOPE_TASKS,
    SCOPES_IDENTITY,
    write_token_file,
)
from zerknij.platform import private_files

FIX = "uruchom zerknij auth google --account work"


@pytest.fixture(autouse=True)
def clean_masker() -> Iterator[None]:
    masker.clear()
    yield
    masker.clear()


@pytest.fixture
def token_path(tmp_path: Path) -> Path:
    return tmp_path / "google" / "token-work.json"


def account_for(path: Path, refresh: FakeRefresh, **kwargs: Any) -> GoogleAccount:
    return GoogleAccount("work", EMAIL, path, **MASKING, refresh=refresh, **kwargs)


async def failure_of(account: GoogleAccount, scopes: tuple[str, ...]) -> SourceFailure:
    with pytest.raises(SourceFailure) as excinfo:
        await account.access_token(scopes)
    return excinfo.value


async def test_valid_token_is_returned_without_refresh(token_path: Path) -> None:
    write_token_file(token_path, token_info())
    refresh = FakeRefresh()
    account = account_for(token_path, refresh)
    assert await account.access_token((SCOPE_CALENDAR,)) == OLD_TOKEN
    assert refresh.calls == 0
    assert account.name == "work"
    assert account.sub == "1234567890"
    assert account.granted_scopes == frozenset([*SCOPES_IDENTITY, SCOPE_CALENDAR])


async def test_expired_token_is_refreshed_once(token_path: Path) -> None:
    write_token_file(token_path, token_info(expiry=expiry(-timedelta(hours=1))))
    refresh = FakeRefresh()
    account = account_for(token_path, refresh)
    assert await account.access_token((SCOPE_CALENDAR,)) == "ya29.odswiezony-1"
    assert await account.access_token((SCOPE_CALENDAR,)) == "ya29.odswiezony-1"
    assert refresh.calls == 1


async def test_parallel_calls_share_one_refresh(token_path: Path) -> None:
    write_token_file(token_path, token_info(expiry=expiry(-timedelta(hours=1))))
    refresh = FakeRefresh()
    account = account_for(token_path, refresh)
    tokens = await asyncio.gather(
        account.access_token((SCOPE_CALENDAR,)), account.access_token((SCOPE_CALENDAR,))
    )
    assert tokens == ["ya29.odswiezony-1", "ya29.odswiezony-1"]
    assert refresh.calls == 1


async def test_refresh_timeout_does_not_start_second_thread(token_path: Path) -> None:
    write_token_file(token_path, token_info(expiry=expiry(-timedelta(hours=1))))
    gate = threading.Event()
    refresh = FakeRefresh(gate=gate)
    account = account_for(token_path, refresh, refresh_timeout_s=0.1)
    try:
        for _ in range(2):
            failure = await failure_of(account, (SCOPE_CALENDAR,))
            assert failure.kind is ErrorKind.NETWORK
            assert failure.message == "Google (work): przekroczono czas odświeżania tokenu"
            assert refresh.calls == 1
    finally:
        gate.set()
    assert await account.access_token((SCOPE_CALENDAR,)) == "ya29.odswiezony-1"
    assert refresh.calls == 1


async def test_invalidate_forces_refresh(token_path: Path) -> None:
    write_token_file(token_path, token_info())
    refresh = FakeRefresh()
    account = account_for(token_path, refresh)
    assert await account.access_token((SCOPE_CALENDAR,)) == OLD_TOKEN
    account.invalidate()
    assert await account.access_token((SCOPE_CALENDAR,)) == "ya29.odswiezony-1"
    assert await account.access_token((SCOPE_CALENDAR,)) == "ya29.odswiezony-1"
    assert refresh.calls == 1


async def test_invalid_grant_is_auth_without_server_text(token_path: Path) -> None:
    write_token_file(token_path, token_info(expiry=expiry(-timedelta(hours=1))))
    error = RefreshError(
        "invalid_grant: Token has been expired or revoked.",
        {"error": "invalid_grant", "error_description": "Token has been expired or revoked."},
    )
    failure = await failure_of(account_for(token_path, FakeRefresh(error)), (SCOPE_CALENDAR,))
    assert failure.kind is ErrorKind.AUTH
    assert failure.message == f"Google (work): token unieważniony (invalid_grant), {FIX}"
    assert "expired or revoked" not in failure.message


async def test_invalid_grant_in_plain_text_response(token_path: Path) -> None:
    write_token_file(token_path, token_info(expiry=expiry(-timedelta(hours=1))))
    error = RefreshError("invalid_grant: SEKRET-TRESC", "invalid_grant SEKRET-TRESC")
    failure = await failure_of(account_for(token_path, FakeRefresh(error)), (SCOPE_CALENDAR,))
    assert failure.message == f"Google (work): token unieważniony (invalid_grant), {FIX}"


@pytest.mark.parametrize(
    ("error", "kind", "message"),
    [
        (
            RefreshError("SEKRET-TRESC", {"error": "internal_failure"}, retryable=True),
            ErrorKind.NETWORK,
            "Google (work): serwer tokenów niedostępny",
        ),
        (
            RefreshError("SEKRET-TRESC", {"error": "unauthorized_client"}),
            ErrorKind.AUTH,
            f"Google (work): odświeżenie tokenu odrzucone, {FIX}",
        ),
        (
            RefreshError("SEKRET-TRESC"),
            ErrorKind.AUTH,
            f"Google (work): odświeżenie tokenu odrzucone, {FIX}",
        ),
        (
            TransportError("SEKRET-TRESC"),
            ErrorKind.NETWORK,
            "Google (work): błąd połączenia przy odświeżaniu tokenu (TransportError)",
        ),
    ],
)
async def test_refresh_errors(
    token_path: Path, error: Exception, kind: ErrorKind, message: str
) -> None:
    write_token_file(token_path, token_info(expiry=expiry(-timedelta(hours=1))))
    failure = await failure_of(account_for(token_path, FakeRefresh(error)), (SCOPE_CALENDAR,))
    assert failure.kind is kind
    assert failure.message == message
    assert "SEKRET-TRESC" not in failure.message


async def test_failed_refresh_is_retried_on_next_call(token_path: Path) -> None:
    write_token_file(token_path, token_info(expiry=expiry(-timedelta(hours=1))))
    refresh = FakeRefresh(TransportError("chwilowy"))
    account = account_for(token_path, refresh)
    await failure_of(account, (SCOPE_CALENDAR,))
    refresh.error = None
    assert await account.access_token((SCOPE_CALENDAR,)) == "ya29.odswiezony-2"


async def test_missing_file(token_path: Path) -> None:
    failure = await failure_of(account_for(token_path, FakeRefresh()), (SCOPE_CALENDAR,))
    assert failure.kind is ErrorKind.AUTH
    assert failure.message == f"Google (work): brak tokenu, {FIX}"


@pytest.mark.linux_only  # Linux mode in the message
async def test_wide_mode(token_path: Path) -> None:
    write_token_file(token_path, token_info())
    os.chmod(token_path, 0o644)
    failure = await failure_of(account_for(token_path, FakeRefresh()), (SCOPE_CALENDAR,))
    assert failure.kind is ErrorKind.AUTH
    assert failure.message == "Google (work): plik token-work.json ma uprawnienia 644, wymagane 600"


@pytest.mark.linux_only  # Linux mode in the message
async def test_mode_is_checked_on_every_call(token_path: Path) -> None:
    write_token_file(token_path, token_info())
    account = account_for(token_path, FakeRefresh())
    assert await account.access_token((SCOPE_CALENDAR,)) == OLD_TOKEN
    os.chmod(token_path, 0o640)
    failure = await failure_of(account, (SCOPE_CALENDAR,))
    assert failure.message == "Google (work): plik token-work.json ma uprawnienia 640, wymagane 600"


def replace_with_plain_copy(path: Path) -> None:
    """The same bytes in a new file with the directory's inherited ACL."""
    plain = path.with_name("plain.json")
    plain.write_bytes(path.read_bytes())
    os.replace(plain, path)


@pytest.mark.windows_only
async def test_inherited_acl_is_checked_on_every_call(token_path: Path) -> None:
    write_token_file(token_path, token_info())
    account = account_for(token_path, FakeRefresh())
    assert await account.access_token((SCOPE_CALENDAR,)) == OLD_TOKEN
    replace_with_plain_copy(token_path)
    failure = await failure_of(account, (SCOPE_CALENDAR,))
    assert failure.kind is ErrorKind.AUTH
    assert failure.message == (
        "Google (work): plik token-work.json ma uprawnienia z dostępem dla innych (ACL), "
        "wymagane tylko dla właściciela"
    )


@pytest.mark.parametrize(
    "content",
    [
        b"{nie json SEKRET-TRESC",
        json.dumps(token_info(sub="")).encode(),
        json.dumps(token_info(expiry="jutro SEKRET-TRESC")).encode(),
    ],
)
async def test_unreadable_file(token_path: Path, content: bytes) -> None:
    token_path.parent.mkdir(mode=0o700)
    fd = os.open(token_path, os.O_WRONLY | os.O_CREAT, 0o600)
    private_files.apply_mode(fd, 0o600)
    os.write(fd, content)
    os.close(fd)
    failure = await failure_of(account_for(token_path, FakeRefresh()), (SCOPE_CALENDAR,))
    assert failure.kind is ErrorKind.AUTH
    assert failure.message == f"Google (work): nieczytelny plik tokenu, {FIX}"


async def test_other_email(token_path: Path) -> None:
    write_token_file(token_path, token_info(email="inny@example.com"))
    failure = await failure_of(account_for(token_path, FakeRefresh()), (SCOPE_CALENDAR,))
    assert failure.kind is ErrorKind.AUTH
    assert failure.message == (
        f"Google (work): token dla innego adresu niż google.accounts.work.email, {FIX}"
    )


async def test_email_compared_without_case(token_path: Path) -> None:
    write_token_file(token_path, token_info(email="A@Example.COM"))
    account = account_for(token_path, FakeRefresh())
    assert await account.access_token((SCOPE_CALENDAR,)) == OLD_TOKEN


async def test_missing_scope(token_path: Path) -> None:
    write_token_file(token_path, token_info())
    failure = await failure_of(account_for(token_path, FakeRefresh()), (SCOPE_TASKS,))
    assert failure.kind is ErrorKind.AUTH
    assert failure.message == f"Google (work): token bez wymaganych uprawnień, {FIX}"


async def test_new_file_is_picked_up_without_new_object(token_path: Path) -> None:
    write_token_file(token_path, token_info())
    refresh = FakeRefresh()
    account = account_for(token_path, refresh)
    assert await account.access_token((SCOPE_CALENDAR,)) == OLD_TOKEN
    new_scopes = sorted([*SCOPES_IDENTITY, SCOPE_CALENDAR, SCOPE_TASKS])
    write_token_file(
        token_path, token_info(token="ya29.nowy-z-auth-google", scopes=new_scopes, sub="987")
    )
    assert await account.access_token((SCOPE_TASKS,)) == "ya29.nowy-z-auth-google"
    assert account.sub == "987"
    assert SCOPE_TASKS in account.granted_scopes
    assert refresh.calls == 0


async def test_broken_new_file_stops_using_old_token(token_path: Path) -> None:
    write_token_file(token_path, token_info())
    account = account_for(token_path, FakeRefresh())
    assert await account.access_token((SCOPE_CALENDAR,)) == OLD_TOKEN
    os.unlink(token_path)
    failure = await failure_of(account, (SCOPE_CALENDAR,))
    assert failure.message == f"Google (work): brak tokenu, {FIX}"


async def test_sub_before_load_is_auth(token_path: Path) -> None:
    account = account_for(token_path, FakeRefresh())
    with pytest.raises(SourceFailure) as excinfo:
        _ = account.sub
    assert excinfo.value.kind is ErrorKind.AUTH
    assert excinfo.value.message == (
        f"Google (work): brak identyfikatora użytkownika w tokenie, {FIX}"
    )
    assert account.granted_scopes == frozenset()


async def test_secrets_are_masked_and_old_token_released(token_path: Path) -> None:
    write_token_file(token_path, token_info(expiry=expiry(-timedelta(hours=1))))
    account = account_for(token_path, FakeRefresh())
    assert await account.access_token((SCOPE_CALENDAR,)) == "ya29.odswiezony-1"
    assert masker.mask_text(REFRESH_TOKEN) == MASK
    assert masker.mask_text(CLIENT_SECRET) == MASK
    assert masker.mask_text("ya29.odswiezony-1") == MASK
    assert masker.mask_text(OLD_TOKEN) == OLD_TOKEN


async def test_masking_goes_through_the_given_callables(token_path: Path) -> None:
    """Only `mask`/`unmask` (the module context's), never the global masker directly."""
    write_token_file(token_path, token_info(expiry=expiry(-timedelta(hours=1))))
    masked: list[str] = []
    unmasked: list[str] = []
    account = GoogleAccount(
        "work", EMAIL, token_path, mask=masked.append, unmask=unmasked.append, refresh=FakeRefresh()
    )
    assert await account.access_token((SCOPE_CALENDAR,)) == "ya29.odswiezony-1"
    assert masked == [REFRESH_TOKEN, CLIENT_SECRET, OLD_TOKEN, "ya29.odswiezony-1"]
    assert unmasked == [OLD_TOKEN]
    assert masker.mask_text(REFRESH_TOKEN) == REFRESH_TOKEN


async def test_loaded_access_token_is_masked(token_path: Path) -> None:
    write_token_file(token_path, token_info())
    account = account_for(token_path, FakeRefresh())
    await account.access_token((SCOPE_CALENDAR,))
    assert masker.mask_text(OLD_TOKEN) == MASK


class RecordingSession(requests.Session):
    """A `requests` session without network: records requests and replies with a new token."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def request(  # type: ignore[override]
        self, method: str, url: str, **kwargs: Any
    ) -> requests.Response:
        self.calls.append((method, url, kwargs))
        response = requests.Response()
        response.status_code = 200
        response.headers["Content-Type"] = "application/json"
        body = {
            "access_token": "ya29.z-sesji",
            "expires_in": 3599,
            "scope": " ".join([*SCOPES_IDENTITY, SCOPE_CALENDAR]),
            "token_type": "Bearer",
        }
        response._content = json.dumps(body).encode()
        return response


async def test_default_refresh_uses_session_with_timeouts(token_path: Path) -> None:
    write_token_file(token_path, token_info(expiry=expiry(-timedelta(hours=1))))
    session = RecordingSession()
    account = GoogleAccount("work", EMAIL, token_path, **MASKING, refresh=default_refresh(session))
    assert await account.access_token((SCOPE_CALENDAR,)) == "ya29.z-sesji"
    token_calls = [
        call for call in session.calls if call[1] == "https://oauth2.googleapis.com/token"
    ]
    assert len(token_calls) == 1
    assert all(call[2]["timeout"] == (5, 10) for call in session.calls)
