"""Klient Jiry: przejścia ticketu (spec §9)."""

import json
from collections.abc import AsyncIterator

import httpx
import pytest
import respx

from deskstation.core.errors import SourceFailure
from deskstation.integrations.atlassian import ResourceNotFound
from deskstation.integrations.jira import JiraClient
from tests.helpers.jira_fixtures import CREDENTIALS, GATEWAY, transitions_body

PATH = "/rest/api/3/issue/DEMO-101/transitions"


@pytest.fixture
async def client() -> AsyncIterator[JiraClient]:
    async with httpx.AsyncClient() as http:
        yield JiraClient(http, api_url=GATEWAY, credentials=CREDENTIALS)


async def test_transitions_returns_raw_entries(
    respx_mock: respx.MockRouter, client: JiraClient
) -> None:
    body = transitions_body(("31", "Do testów", "To Test"), ("41", "Zamknij", "Closed"))
    route = respx_mock.get(GATEWAY + PATH).mock(return_value=httpx.Response(200, json=body))
    assert await client.transitions("DEMO-101") == body["transitions"]
    assert route.call_count == 1


async def test_transitions_of_missing_ticket_is_resource_not_found(
    respx_mock: respx.MockRouter, client: JiraClient
) -> None:
    respx_mock.get(GATEWAY + PATH).mock(return_value=httpx.Response(404, text="SEKRET"))
    with pytest.raises(ResourceNotFound) as info:
        await client.transitions("DEMO-101")
    assert "SEKRET" not in info.value.message


async def test_transitions_with_unexpected_shape_is_internal(
    respx_mock: respx.MockRouter, client: JiraClient
) -> None:
    respx_mock.get(GATEWAY + PATH).mock(return_value=httpx.Response(200, json={"SEKRET": 1}))
    with pytest.raises(SourceFailure) as info:
        await client.transitions("DEMO-101")
    assert info.value.kind == "internal"
    assert "SEKRET" not in info.value.message


async def test_transition_posts_exact_body(
    respx_mock: respx.MockRouter, client: JiraClient
) -> None:
    route = respx_mock.post(GATEWAY + PATH).mock(return_value=httpx.Response(204))
    assert await client.transition("DEMO-101", "31") is None
    request = route.calls.last.request
    assert json.loads(request.content) == {"transition": {"id": "31"}}


async def test_transition_error_message_has_no_body(
    respx_mock: respx.MockRouter, client: JiraClient
) -> None:
    respx_mock.post(GATEWAY + PATH).mock(return_value=httpx.Response(503, text="SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await client.transition("DEMO-101", "31")
    assert info.value.message == "Jira: HTTP 503"
