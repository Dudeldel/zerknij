"""Klient Jiry: JQL, wyszukiwanie ze stronicowaniem, lista statusów (spec §7.4)."""

import base64
import json

import httpx
import pytest
import respx

from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind
from deskstation.integrations.jira import (
    AUTH_HINT,
    MAX_PAGES,
    SEARCH_FIELDS,
    JiraClient,
    build_jql,
    issue_url,
)
from tests.helpers.jira_fixtures import (
    CREDENTIALS,
    GATEWAY,
    SITE,
    STATUSES,
    issue,
    search_page,
    status_list,
)

SEARCH = "/rest/api/3/search/jql"
STATUS = "/rest/api/3/status"
JQL = 'assignee = currentUser() AND status IN ("Draft", "To Dev", "In Dev") ORDER BY updated DESC'


def test_build_jql_quotes_every_status() -> None:
    assert build_jql(STATUSES) == JQL


def test_build_jql_escapes_quote_and_backslash() -> None:
    assert '"A\\"B"' in build_jql(['A"B'])
    assert '"A\\\\B"' in build_jql(["A\\B"])


def test_issue_url() -> None:
    assert issue_url(SITE, "DEMO-101") == "https://demo.atlassian.net/browse/DEMO-101"


async def search(api_url: str = SITE) -> list[dict[str, object]]:
    async with httpx.AsyncClient() as http:
        client = JiraClient(http, api_url=api_url, credentials=CREDENTIALS)
        return await client.search(JQL)


async def test_search_single_page(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(SITE + SEARCH).mock(
        return_value=httpx.Response(200, json=search_page([issue("DEMO-101")]))
    )
    assert [item["key"] for item in await search()] == ["DEMO-101"]
    assert route.call_count == 1
    assert json.loads(route.calls.last.request.content) == {
        "jql": JQL,
        "fields": SEARCH_FIELDS,
        "maxResults": 50,
    }
    assert SEARCH_FIELDS == ["summary", "status", "issuetype", "priority", "project", "updated"]


async def test_search_follows_next_page_token(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(SITE + SEARCH).mock(
        side_effect=[
            httpx.Response(200, json=search_page([issue("DEMO-101")], "t2")),
            httpx.Response(200, json=search_page([issue("DEMO-102")])),
        ]
    )
    assert [item["key"] for item in await search()] == ["DEMO-101", "DEMO-102"]
    first, second = (json.loads(call.request.content) for call in route.calls)
    assert "nextPageToken" not in first
    assert second == {**first, "nextPageToken": "t2"}


@pytest.mark.parametrize("token", [None, ""])
async def test_search_ends_without_a_usable_token(
    respx_mock: respx.MockRouter, token: str | None
) -> None:
    page = {"issues": [issue("DEMO-101")], "nextPageToken": token}
    route = respx_mock.post(SITE + SEARCH).mock(return_value=httpx.Response(200, json=page))
    assert len(await search()) == 1
    assert route.call_count == 1


async def test_search_ends_on_is_last(respx_mock: respx.MockRouter) -> None:
    page = {**search_page([issue("DEMO-101")], "t2"), "isLast": True}
    route = respx_mock.post(SITE + SEARCH).mock(return_value=httpx.Response(200, json=page))
    assert len(await search()) == 1
    assert route.call_count == 1


async def test_search_stops_at_page_limit(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(SITE + SEARCH).mock(
        return_value=httpx.Response(200, json=search_page([issue("DEMO-101")], "again"))
    )
    assert len(await search()) == MAX_PAGES
    assert route.call_count == MAX_PAGES


@pytest.mark.parametrize(
    ("body", "error"),
    [({"total": 0}, "KeyError"), ({"issues": "SEKRET"}, "TypeError"), ("SEKRET", "TypeError")],
)
async def test_search_unexpected_shape_is_internal_without_response_text(
    respx_mock: respx.MockRouter, body: object, error: str
) -> None:
    respx_mock.post(SITE + SEARCH).mock(return_value=httpx.Response(200, json=body))
    with pytest.raises(SourceFailure) as info:
        await search()
    assert info.value.kind == ErrorKind.INTERNAL
    assert info.value.message == f"Jira: nieoczekiwany kształt odpowiedzi ({error})"
    assert "SEKRET" not in info.value.message


async def test_gateway_api_base_is_used_instead_of_site(respx_mock: respx.MockRouter) -> None:
    # Route'y tylko dla bramki: zapytanie na SITE rzuciłoby błędem niezamockowanego zapytania.
    found = respx_mock.post(GATEWAY + SEARCH).mock(
        return_value=httpx.Response(200, json=search_page([issue("DEMO-101")]))
    )
    names = respx_mock.get(GATEWAY + STATUS).mock(
        return_value=httpx.Response(200, json=status_list(["Draft"]))
    )
    async with httpx.AsyncClient() as http:
        client = JiraClient(http, api_url=GATEWAY, credentials=CREDENTIALS)
        assert len(await client.search(JQL)) == 1
        assert await client.status_names() == ["Draft"]
    assert found.called and names.called


async def test_without_api_base_requests_go_to_site(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(SITE + STATUS).mock(
        return_value=httpx.Response(200, json=status_list(["Draft"]))
    )
    async with httpx.AsyncClient() as http:
        client = JiraClient(http, api_url=SITE, credentials=CREDENTIALS)
        await client.status_names()
    assert route.called


async def test_basic_auth_header(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(SITE + STATUS).mock(return_value=httpx.Response(200, json=[]))
    async with httpx.AsyncClient() as http:
        await JiraClient(http, api_url=SITE, credentials=CREDENTIALS).status_names()
    expected = base64.b64encode(b"ktos@example.invalid:test-token-jira-123").decode()
    assert route.calls.last.request.headers["Authorization"] == f"Basic {expected}"


async def test_unauthorized_is_auth_with_hint_and_no_body(respx_mock: respx.MockRouter) -> None:
    respx_mock.post(SITE + SEARCH).mock(return_value=httpx.Response(401, text="SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await search()
    assert info.value.kind == ErrorKind.AUTH
    assert info.value.message == (
        "Jira: HTTP 401, sprawdź jira w secrets.yaml; "
        "token z zakresami wymaga jira.api_base z api.atlassian.com"
    )
    assert info.value.message.endswith(AUTH_HINT)
    assert "SEKRET" not in info.value.message


async def test_status_names_are_unique_in_order_and_skip_entries_without_name(
    respx_mock: respx.MockRouter,
) -> None:
    body = [
        *status_list(["Draft", "To Dev"]),
        {"id": "9", "description": "SEKRET"},
        *status_list(["To Dev", "In Dev"]),
    ]
    respx_mock.get(SITE + STATUS).mock(return_value=httpx.Response(200, json=body))
    async with httpx.AsyncClient() as http:
        client = JiraClient(http, api_url=SITE, credentials=CREDENTIALS)
        assert await client.status_names() == ["Draft", "To Dev", "In Dev"]


async def test_status_names_non_list_is_internal(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(SITE + STATUS).mock(return_value=httpx.Response(200, json={"x": "SEKRET"}))
    async with httpx.AsyncClient() as http:
        client = JiraClient(http, api_url=SITE, credentials=CREDENTIALS)
        with pytest.raises(SourceFailure) as info:
            await client.status_names()
    assert info.value.kind == ErrorKind.INTERNAL
    assert info.value.message == "Jira: nieoczekiwany kształt odpowiedzi (TypeError)"
