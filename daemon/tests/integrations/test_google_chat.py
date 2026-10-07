from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import httpx
import pytest
import respx

from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind
from deskstation.integrations.google_account import GoogleAccount
from deskstation.integrations.google_auth import SCOPES_CHAT, SCOPES_IDENTITY, write_token_file
from deskstation.integrations.google_chat import API, SERVICE, ChatClient
from tests.helpers.chat import ME_SUB, SECRET
from tests.helpers.google import OLD_TOKEN, FakeRefresh, token_info

SPACES_URL = f"{API}/spaces"
SPACES_FIELDS = "spaces(name,displayName,spaceType,lastActiveTime),nextPageToken"
NO_CHAT_APP = (
    "Google Chat: HTTP 404 (brak konfiguracji Chat App w Google Cloud, zob. docs/setup.md)"
)


@pytest.fixture
def account(tmp_path: Path) -> GoogleAccount:
    path = tmp_path / "google" / "token-work.json"
    write_token_file(path, token_info(scopes=sorted([*SCOPES_IDENTITY, *SCOPES_CHAT]), sub=ME_SUB))
    return GoogleAccount("work", "a@example.com", path, refresh=FakeRefresh())


@pytest.fixture
async def client(account: GoogleAccount) -> AsyncIterator[ChatClient]:
    async with httpx.AsyncClient() as http:
        yield ChatClient(http, account)


def space_calls(client: ChatClient) -> list[Callable[[], Awaitable[object]]]:
    return [
        lambda: client.read_state("S1"),
        lambda: client.notification_setting("S1"),
        lambda: client.unread_messages("S1", "2026-10-01T10:00:00Z"),
        lambda: client.members("S1"),
    ]


def secret_error(status: int, reason: str | None = None) -> httpx.Response:
    error: dict[str, object] = {"code": status, "message": SECRET}
    if reason is not None:
        error["errors"] = [{"reason": reason, "message": SECRET}]
    return httpx.Response(status, json={"error": error})


def test_scopes_chat_end_with_space_settings() -> None:
    assert SCOPES_CHAT == (
        "https://www.googleapis.com/auth/chat.spaces.readonly",
        "https://www.googleapis.com/auth/chat.messages.readonly",
        "https://www.googleapis.com/auth/chat.users.readstate.readonly",
        "https://www.googleapis.com/auth/chat.memberships.readonly",
        "https://www.googleapis.com/auth/chat.users.spacesettings",
    )


def test_constants() -> None:
    assert API == "https://chat.googleapis.com/v1"
    assert SERVICE == "Google Chat"


async def test_self_user_is_users_sub(client: ChatClient) -> None:
    assert await client.self_user() == f"users/{ME_SUB}"


async def test_list_spaces_follows_pages_with_exact_params(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(SPACES_URL).mock(
        side_effect=[
            httpx.Response(200, json={"spaces": [{"name": "spaces/A"}], "nextPageToken": "p2"}),
            httpx.Response(200, json={"spaces": [{"name": "spaces/B"}], "nextPageToken": ""}),
        ]
    )
    spaces = await client.list_spaces()
    assert [item["name"] for item in spaces] == ["spaces/A", "spaces/B"]
    first, second = (call.request for call in route.calls)
    assert first.headers["Authorization"] == f"Bearer {OLD_TOKEN}"
    base = {"pageSize": "1000", "fields": SPACES_FIELDS}
    assert dict(first.url.params) == base
    assert dict(second.url.params) == {**base, "pageToken": "p2"}


async def test_list_spaces_without_spaces_is_empty(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(SPACES_URL).mock(return_value=httpx.Response(200, json={}))
    assert await client.list_spaces() == []


async def test_list_spaces_404_is_config_with_hint(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(SPACES_URL).mock(return_value=secret_error(404))
    with pytest.raises(SourceFailure) as info:
        await client.list_spaces()
    assert info.value.kind is ErrorKind.CONFIG
    assert info.value.message == NO_CHAT_APP


@pytest.mark.parametrize(
    ("status", "kind"),
    [(500, ErrorKind.NETWORK), (403, ErrorKind.AUTH), (429, ErrorKind.RATE_LIMIT)],
)
async def test_list_spaces_errors_are_classified_without_body(
    client: ChatClient, respx_mock: respx.MockRouter, status: int, kind: ErrorKind
) -> None:
    respx_mock.get(SPACES_URL).mock(return_value=secret_error(status))
    with pytest.raises(SourceFailure) as info:
        await client.list_spaces()
    assert info.value.kind is kind
    assert info.value.message.startswith(f"Google Chat: HTTP {status}")
    assert SECRET not in info.value.message


async def test_list_spaces_unexpected_shape_is_internal(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(SPACES_URL).mock(return_value=httpx.Response(200, json=[SECRET]))
    with pytest.raises(SourceFailure) as info:
        await client.list_spaces()
    assert info.value.kind is ErrorKind.INTERNAL
    assert info.value.message == "Google Chat: nieoczekiwany kształt odpowiedzi (list)"


async def test_list_spaces_items_not_a_list_is_internal(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(SPACES_URL).mock(return_value=httpx.Response(200, json={"spaces": SECRET}))
    with pytest.raises(SourceFailure) as info:
        await client.list_spaces()
    assert info.value.message == "Google Chat: nieoczekiwany kształt odpowiedzi (str)"
    assert SECRET not in info.value.message


async def test_read_state_quotes_space_id(client: ChatClient, respx_mock: respx.MockRouter) -> None:
    route = respx_mock.route(method="GET").mock(
        return_value=httpx.Response(200, json={"lastReadTime": "2026-10-01T10:00:00Z"})
    )
    assert await client.read_state("a/b?c") == {"lastReadTime": "2026-10-01T10:00:00Z"}
    request = route.calls.last.request
    assert request.url.raw_path == b"/v1/users/me/spaces/a%2Fb%3Fc/spaceReadState"
    assert request.headers["Authorization"] == f"Bearer {OLD_TOKEN}"


async def test_notification_setting_gets_exact_url_without_params(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    url = f"{API}/users/me/spaces/AAAA/spaceNotificationSetting"
    route = respx_mock.get(url).mock(
        return_value=httpx.Response(200, json={"muteSetting": "MUTED"})
    )
    assert await client.notification_setting("AAAA") == {"muteSetting": "MUTED"}
    request = route.calls.last.request
    assert request.url.params == httpx.QueryParams()
    assert request.headers["Authorization"] == f"Bearer {OLD_TOKEN}"


async def test_notification_setting_quotes_space_id(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.route(method="GET").mock(return_value=httpx.Response(200, json={}))
    assert await client.notification_setting("a/b?c") == {}
    path = b"/v1/users/me/spaces/a%2Fb%3Fc/spaceNotificationSetting"
    assert route.calls.last.request.url.raw_path == path


async def test_notification_setting_403_rate_limit_is_not_skipped(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.route(method="GET").mock(return_value=secret_error(403, "rateLimitExceeded"))
    with pytest.raises(SourceFailure) as info:
        await client.notification_setting("S1")
    assert info.value.kind is ErrorKind.RATE_LIMIT


async def test_unread_messages_exact_params_with_original_last_read_time(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(f"{API}/spaces/S1/messages").mock(
        return_value=httpx.Response(200, json={"messages": [{"name": "spaces/S1/messages/M1"}]})
    )
    messages = await client.unread_messages("S1", "2026-10-01T10:00:00.123456789Z")
    assert messages == [{"name": "spaces/S1/messages/M1"}]
    assert len(route.calls) == 1
    assert dict(route.calls.last.request.url.params) == {
        "filter": 'createTime > "2026-10-01T10:00:00.123456789Z"',
        "orderBy": "createTime desc",
        "pageSize": "25",
    }


async def test_unread_messages_empty_body_is_empty_list(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(f"{API}/spaces/S1/messages").mock(return_value=httpx.Response(200, json={}))
    assert await client.unread_messages("S1", "2026-10-01T10:00:00Z") == []


async def test_members_follows_pages(client: ChatClient, respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(f"{API}/spaces/S1/members").mock(
        side_effect=[
            httpx.Response(200, json={"memberships": [{"name": "m1"}], "nextPageToken": "p2"}),
            httpx.Response(200, json={"memberships": [{"name": "m2"}]}),
        ]
    )
    assert await client.members("S1") == [{"name": "m1"}, {"name": "m2"}]
    first, second = (call.request for call in route.calls)
    assert dict(first.url.params) == {"pageSize": "1000"}
    assert dict(second.url.params) == {"pageSize": "1000", "pageToken": "p2"}


@pytest.mark.parametrize("status", [403, 404])
async def test_space_methods_return_none_on_403_and_404(
    client: ChatClient, respx_mock: respx.MockRouter, status: int
) -> None:
    respx_mock.route(method="GET").mock(return_value=secret_error(status))
    assert await client.read_state("S1") is None
    assert await client.notification_setting("S1") is None
    assert await client.unread_messages("S1", "2026-10-01T10:00:00Z") is None
    assert await client.members("S1") is None


async def test_members_404_on_later_page_is_none(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(f"{API}/spaces/S1/members").mock(
        side_effect=[
            httpx.Response(200, json={"memberships": [{"name": "m1"}], "nextPageToken": "p2"}),
            secret_error(404),
        ]
    )
    assert await client.members("S1") is None


@pytest.mark.parametrize(
    ("status", "kind"),
    [(500, ErrorKind.NETWORK), (429, ErrorKind.RATE_LIMIT), (400, ErrorKind.CONFIG)],
)
async def test_space_methods_raise_other_errors_without_body(
    client: ChatClient, respx_mock: respx.MockRouter, status: int, kind: ErrorKind
) -> None:
    respx_mock.route(method="GET").mock(return_value=secret_error(status))
    for call in space_calls(client):
        with pytest.raises(SourceFailure) as info:
            await call()
        assert info.value.kind is kind
        assert SECRET not in info.value.message


async def test_space_403_rate_limit_is_not_skipped(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.route(method="GET").mock(return_value=secret_error(403, "rateLimitExceeded"))
    with pytest.raises(SourceFailure) as info:
        await client.read_state("S1")
    assert info.value.kind is ErrorKind.RATE_LIMIT


async def test_space_methods_unexpected_shape_is_internal(
    client: ChatClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.route(method="GET").mock(return_value=httpx.Response(200, json=[SECRET]))
    for call in space_calls(client):
        with pytest.raises(SourceFailure) as info:
            await call()
        assert info.value.kind is ErrorKind.INTERNAL
        assert info.value.message == "Google Chat: nieoczekiwany kształt odpowiedzi (list)"
