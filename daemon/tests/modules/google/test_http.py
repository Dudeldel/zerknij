from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from tests.helpers.google import MASKING, OLD_TOKEN, FakeRefresh, token_info
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.logging_setup import masker
from zerknij.modules.google.account import GoogleAccount
from zerknij.modules.google.auth import SCOPE_CALENDAR, write_token_file
from zerknij.modules.google.http import (
    check_google_response,
    google_json,
    google_request,
)

SERVICE = "Google Calendar"
URL = "https://www.googleapis.com/calendar/v3/users/me/calendarList"
SCOPES = (SCOPE_CALENDAR,)
SECRET_BODY = "SEKRET-TRESC"


@pytest.fixture(autouse=True)
def clean_masker() -> Iterator[None]:
    masker.clear()
    yield
    masker.clear()


def google_error(
    code: int, reasons: tuple[str, ...] = (), details: tuple[str, ...] = ()
) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": f"{SECRET_BODY} komunikat serwera",
            "errors": [
                {"message": SECRET_BODY, "domain": "usageLimits", "reason": reason}
                for reason in reasons
            ],
            "status": "PERMISSION_DENIED",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                    "reason": reason,
                    "domain": "googleapis.com",
                    "metadata": {"service": SECRET_BODY},
                }
                for reason in details
            ],
        }
    }


def failure_for(response: httpx.Response) -> SourceFailure:
    with pytest.raises(SourceFailure) as excinfo:
        check_google_response(response, SERVICE, "work")
    assert SECRET_BODY not in excinfo.value.message
    return excinfo.value


def test_success_passes() -> None:
    check_google_response(httpx.Response(200, json={"items": []}), SERVICE, "work")


def test_401_is_auth_with_hint() -> None:
    failure = failure_for(httpx.Response(401, json=google_error(401)))
    assert failure.kind is ErrorKind.AUTH
    assert failure.message == (
        "Google Calendar: HTTP 401 (uruchom zerknij auth google --account work)"
    )


@pytest.mark.parametrize(
    "body",
    [
        google_error(403, reasons=("rateLimitExceeded",)),
        google_error(403, reasons=("userRateLimitExceeded",)),
        google_error(403, reasons=("quotaExceeded",)),
        google_error(403, details=("RATE_LIMIT_EXCEEDED",)),
    ],
)
def test_403_rate_limit(body: dict[str, Any]) -> None:
    failure = failure_for(httpx.Response(403, json=body))
    assert failure.kind is ErrorKind.RATE_LIMIT
    assert failure.message == "Google Calendar: HTTP 403 (limit zapytań)"
    assert failure.retry_after_s is None


def test_403_rate_limit_with_retry_after() -> None:
    response = httpx.Response(
        403,
        json=google_error(403, reasons=("rateLimitExceeded",)),
        headers={"Retry-After": "7"},
    )
    failure = failure_for(response)
    assert failure.kind is ErrorKind.RATE_LIMIT
    assert failure.retry_after_s == 7


@pytest.mark.parametrize(
    "body",
    [
        google_error(403, reasons=("accessNotConfigured",)),
        google_error(403, details=("SERVICE_DISABLED",)),
    ],
)
def test_403_api_disabled(body: dict[str, Any]) -> None:
    failure = failure_for(httpx.Response(403, json=body))
    assert failure.kind is ErrorKind.AUTH
    assert failure.message == (
        "Google Calendar: HTTP 403 (API wyłączone w projekcie Google Cloud, zob. docs/setup.md)"
    )


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(403, json=google_error(403, reasons=("insufficientPermissions",))),
        # A quota reason in an ErrorInfo of another type does not count.
        httpx.Response(
            403,
            json={"error": {"details": [{"@type": "inny", "reason": "RATE_LIMIT_EXCEEDED"}]}},
        ),
        httpx.Response(403, text=f"<html>{SECRET_BODY}</html>"),
        httpx.Response(403, json=[SECRET_BODY]),
        httpx.Response(403, json={"error": SECRET_BODY}),
        httpx.Response(403, json={"error": {"errors": SECRET_BODY, "details": [SECRET_BODY]}}),
    ],
)
def test_other_403_is_auth_with_hint(response: httpx.Response) -> None:
    failure = failure_for(response)
    assert failure.kind is ErrorKind.AUTH
    assert failure.message == (
        "Google Calendar: HTTP 403 (brak uprawnień, uruchom zerknij auth google --account work)"
    )


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        (404, ErrorKind.CONFIG),
        (400, ErrorKind.CONFIG),
        (500, ErrorKind.NETWORK),
        (503, ErrorKind.NETWORK),
        (408, ErrorKind.NETWORK),
    ],
)
def test_other_codes_follow_check_response(code: int, kind: ErrorKind) -> None:
    failure = failure_for(httpx.Response(code, json=google_error(code)))
    assert failure.kind is kind
    assert failure.message == f"Google Calendar: HTTP {code}"


def test_429_uses_retry_after() -> None:
    response = httpx.Response(429, json=google_error(429), headers={"Retry-After": "12"})
    failure = failure_for(response)
    assert failure.kind is ErrorKind.RATE_LIMIT
    assert failure.retry_after_s == 12


@pytest.fixture
def account(tmp_path: Path) -> tuple[GoogleAccount, FakeRefresh]:
    path = tmp_path / "google" / "token-work.json"
    write_token_file(path, token_info())
    refresh = FakeRefresh()
    return GoogleAccount("work", "a@example.com", path, **MASKING, refresh=refresh), refresh


async def test_request_sends_bearer(
    account: tuple[GoogleAccount, FakeRefresh], respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL, params={"maxResults": "5"}).mock(
        return_value=httpx.Response(200, json={"items": []})
    )
    async with httpx.AsyncClient() as http:
        body = await google_json(
            http, account[0], URL, service=SERVICE, scopes=SCOPES, params={"maxResults": 5}
        )
    assert body == {"items": []}
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {OLD_TOKEN}"


async def test_request_sends_method_and_json(
    account: tuple[GoogleAccount, FakeRefresh], respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.patch(URL).mock(return_value=httpx.Response(200, json={}))
    async with httpx.AsyncClient() as http:
        response = await google_request(
            http,
            account[0],
            "PATCH",
            URL,
            service=SERVICE,
            scopes=SCOPES,
            json={"status": "completed"},
        )
    assert response.status_code == 200
    assert route.calls.last.request.content == b'{"status":"completed"}'


async def test_401_refreshes_and_retries_once(
    account: tuple[GoogleAccount, FakeRefresh], respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL).mock(
        side_effect=[httpx.Response(401), httpx.Response(200, json={"ok": True})]
    )
    async with httpx.AsyncClient() as http:
        response = await google_request(
            http, account[0], "GET", URL, service=SERVICE, scopes=SCOPES
        )
    assert response.status_code == 200
    assert [call.request.headers["Authorization"] for call in route.calls] == [
        f"Bearer {OLD_TOKEN}",
        "Bearer ya29.odswiezony-1",
    ]
    assert account[1].calls == 1


async def test_second_401_is_returned(
    account: tuple[GoogleAccount, FakeRefresh], respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL).mock(return_value=httpx.Response(401, text=SECRET_BODY))
    async with httpx.AsyncClient() as http:
        response = await google_request(
            http, account[0], "GET", URL, service=SERVICE, scopes=SCOPES
        )
        assert response.status_code == 401
        assert route.call_count == 2
        assert account[1].calls == 1
        with pytest.raises(SourceFailure) as excinfo:
            await google_json(http, account[0], URL, service=SERVICE, scopes=SCOPES)
    assert excinfo.value.kind is ErrorKind.AUTH
    assert SECRET_BODY not in excinfo.value.message


async def test_transport_error_is_network(
    account: tuple[GoogleAccount, FakeRefresh], respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(URL).mock(side_effect=httpx.ConnectError(SECRET_BODY))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as excinfo:
            await google_json(http, account[0], URL, service=SERVICE, scopes=SCOPES)
    assert excinfo.value.kind is ErrorKind.NETWORK
    assert excinfo.value.message == "Google Calendar: błąd połączenia (ConnectError)"


async def test_non_json_body_is_network(
    account: tuple[GoogleAccount, FakeRefresh], respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(200, text=f"<html>{SECRET_BODY}"))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as excinfo:
            await google_json(http, account[0], URL, service=SERVICE, scopes=SCOPES)
    assert excinfo.value.kind is ErrorKind.NETWORK
    assert SECRET_BODY not in excinfo.value.message


async def test_token_problem_stops_before_request(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(URL).mock(return_value=httpx.Response(200, json={}))
    account = GoogleAccount(
        "work", "a@example.com", tmp_path / "brak.json", **MASKING, refresh=FakeRefresh()
    )
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as excinfo:
            await google_json(http, account, URL, service=SERVICE, scopes=SCOPES)
    assert excinfo.value.kind is ErrorKind.AUTH
    assert not route.called
