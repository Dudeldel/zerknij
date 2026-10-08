import json
from pathlib import Path

import httpx
import pytest
import respx

from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind
from deskstation.integrations.google_account import GoogleAccount
from deskstation.integrations.google_auth import SCOPE_TASKS, SCOPES_IDENTITY, write_token_file
from deskstation.integrations.google_tasks import API, SERVICE, TasksClient
from tests.helpers.google import OLD_TOKEN, FakeRefresh, token_info

SECRET_BODY = "SEKRET-TRESC"
LISTS_URL = f"{API}/users/@me/lists"


@pytest.fixture
def account(tmp_path: Path) -> GoogleAccount:
    path = tmp_path / "google" / "token-private.json"
    write_token_file(path, token_info(scopes=sorted([*SCOPES_IDENTITY, SCOPE_TASKS])))
    return GoogleAccount("private", "a@example.com", path, refresh=FakeRefresh())


def test_constants() -> None:
    assert API == "https://tasks.googleapis.com/tasks/v1"
    assert SERVICE == "Google Tasks"


async def test_task_lists_follows_pages(
    account: GoogleAccount, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(LISTS_URL).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "kind": "tasks#taskLists",
                    "items": [{"id": "L1", "title": "Praca"}],
                    "nextPageToken": "strona-2",
                },
            ),
            httpx.Response(
                200, json={"kind": "tasks#taskLists", "items": [{"id": "L2", "title": "Dom"}]}
            ),
        ]
    )
    async with httpx.AsyncClient() as http:
        lists = await TasksClient(http, account).task_lists()
    assert [item["id"] for item in lists] == ["L1", "L2"]
    first, second = (call.request for call in route.calls)
    assert first.headers["Authorization"] == f"Bearer {OLD_TOKEN}"
    assert dict(first.url.params) == {"maxResults": "100"}
    assert dict(second.url.params) == {"maxResults": "100", "pageToken": "strona-2"}


async def test_task_lists_without_items_is_empty(
    account: GoogleAccount, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(LISTS_URL).mock(return_value=httpx.Response(200, json={"kind": "x"}))
    async with httpx.AsyncClient() as http:
        assert await TasksClient(http, account).task_lists() == []


async def test_tasks_follows_pages_with_exact_params(
    account: GoogleAccount, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(f"{API}/lists/L%3D1/tasks").mock(
        side_effect=[
            httpx.Response(200, json={"items": [{"id": "t1"}], "nextPageToken": "p2"}),
            httpx.Response(200, json={"items": [{"id": "t2"}]}),
        ]
    )
    async with httpx.AsyncClient() as http:
        tasks = await TasksClient(http, account).tasks("L=1")
    assert [item["id"] for item in tasks] == ["t1", "t2"]
    first, second = (call.request for call in route.calls)
    base = {"showCompleted": "false", "showHidden": "false", "maxResults": "100"}
    assert dict(first.url.params) == base
    assert dict(second.url.params) == {**base, "pageToken": "p2"}
    assert first.url.raw_path.startswith(b"/tasks/v1/lists/L%3D1/tasks?")


async def test_tasks_quotes_path_segments(
    account: GoogleAccount, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.route(method="GET").mock(return_value=httpx.Response(200, json={}))
    async with httpx.AsyncClient() as http:
        await TasksClient(http, account).tasks("a/b?c")
    assert route.calls.last.request.url.raw_path.startswith(b"/tasks/v1/lists/a%2Fb%3Fc/tasks?")


async def test_patch_task_sends_exact_body(
    account: GoogleAccount, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.patch(f"{API}/lists/L1/tasks/t1").mock(
        return_value=httpx.Response(200, json={"id": "t1"})
    )
    async with httpx.AsyncClient() as http:
        client = TasksClient(http, account)
        response = await client.patch_task("L1", "t1", {"status": "completed"})
        assert response.status_code == 200
        await client.patch_task("L1", "t1", {"status": "needsAction", "completed": None})
    first, second = (call.request for call in route.calls)
    assert json.loads(first.content) == {"status": "completed"}
    assert json.loads(second.content) == {"status": "needsAction", "completed": None}
    assert b'"completed":null' in second.content.replace(b" ", b"")
    assert second.headers["Authorization"] == f"Bearer {OLD_TOKEN}"
    assert second.headers["Content-Type"] == "application/json"


async def test_patch_task_returns_unchecked_error_response(
    account: GoogleAccount, respx_mock: respx.MockRouter
) -> None:
    respx_mock.patch(f"{API}/lists/L1/tasks/t1").mock(return_value=httpx.Response(404))
    async with httpx.AsyncClient() as http:
        response = await TasksClient(http, account).patch_task("L1", "t1", {"status": "x"})
    assert response.status_code == 404


async def test_http_error_hides_body(account: GoogleAccount, respx_mock: respx.MockRouter) -> None:
    respx_mock.get(LISTS_URL).mock(return_value=httpx.Response(500, text=SECRET_BODY))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await TasksClient(http, account).task_lists()
    assert info.value.kind is ErrorKind.NETWORK
    assert info.value.message == "Google Tasks: HTTP 500"
    assert SECRET_BODY not in info.value.message


@pytest.mark.parametrize(
    "body", [[SECRET_BODY], {"items": SECRET_BODY}, {"items": [], "nextPageToken": 5}]
)
async def test_unexpected_shape_is_internal(
    account: GoogleAccount, respx_mock: respx.MockRouter, body: object
) -> None:
    respx_mock.get(LISTS_URL).mock(return_value=httpx.Response(200, json=body))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await TasksClient(http, account).task_lists()
    assert info.value.kind is ErrorKind.INTERNAL
    assert info.value.message.startswith("Google Tasks: nieoczekiwany kształt odpowiedzi (")
    assert SECRET_BODY not in info.value.message
