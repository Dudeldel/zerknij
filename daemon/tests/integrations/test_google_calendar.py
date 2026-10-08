from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import respx

from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind
from deskstation.integrations.google_account import GoogleAccount
from deskstation.integrations.google_auth import write_token_file
from deskstation.integrations.google_calendar import EVENTS_URL, CalendarClient
from tests.helpers.clock import FakeClock
from tests.helpers.google import OLD_TOKEN, FakeRefresh, token_info

SECRET_BODY = "SEKRET-TRESC"


@pytest.fixture
def account(tmp_path: Path) -> GoogleAccount:
    path = tmp_path / "google" / "token-work.json"
    write_token_file(path, token_info())
    return GoogleAccount("work", "a@example.com", path, refresh=FakeRefresh())


async def test_events_sends_expected_request(
    account: GoogleAccount, respx_mock: respx.MockRouter
) -> None:
    clock = FakeClock()  # 2026-09-29 10:20:06 Europe/Warsaw
    route = respx_mock.get(EVENTS_URL).mock(
        return_value=httpx.Response(200, json={"items": [{"id": "e1"}]})
    )
    async with httpx.AsyncClient() as http:
        body = await CalendarClient(http, account).events(
            clock.now() - timedelta(hours=1), clock.now() + timedelta(hours=24)
        )
    assert body == {"items": [{"id": "e1"}]}
    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {OLD_TOKEN}"
    assert dict(request.url.params) == {
        "timeMin": "2026-09-29T07:20:06Z",
        "timeMax": "2026-09-30T08:20:06Z",
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": "50",
    }
    assert str(request.url).startswith(
        "https://www.googleapis.com/calendar/v3/calendars/primary/events?"
    )


async def test_events_http_error_hides_body(
    account: GoogleAccount, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(EVENTS_URL).mock(return_value=httpx.Response(500, text=SECRET_BODY))
    clock = FakeClock()
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await CalendarClient(http, account).events(clock.now(), clock.now())
    assert info.value.kind is ErrorKind.NETWORK
    assert info.value.message == "Google Calendar: HTTP 500"
    assert SECRET_BODY not in info.value.message


async def test_events_401_twice_is_auth(
    account: GoogleAccount, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(EVENTS_URL).mock(return_value=httpx.Response(401, text=SECRET_BODY))
    clock = FakeClock()
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await CalendarClient(http, account).events(clock.now(), clock.now())
    assert info.value.kind is ErrorKind.AUTH
    assert SECRET_BODY not in info.value.message
    assert route.call_count == 2


async def test_events_non_object_body_is_internal(
    account: GoogleAccount, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(EVENTS_URL).mock(return_value=httpx.Response(200, json=[SECRET_BODY]))
    clock = FakeClock()
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await CalendarClient(http, account).events(clock.now(), clock.now())
    assert info.value.kind is ErrorKind.INTERNAL
    assert SECRET_BODY not in info.value.message
