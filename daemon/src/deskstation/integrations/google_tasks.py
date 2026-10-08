"""Klient Google Tasks (spec §7.9, §9): listy zadań, zadania i zmiana stanu zadania."""

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import httpx

from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind
from deskstation.integrations.google_account import GoogleAccount
from deskstation.integrations.google_auth import SCOPE_TASKS
from deskstation.integrations.google_http import google_json, google_request

API = "https://tasks.googleapis.com/tasks/v1"
SERVICE = "Google Tasks"
# Bez `maxResults` API zwraca 20 list i 20 zadań na stronę; 100 to maksimum dla obu.
MAX_RESULTS = 100


def _segment(value: str) -> str:
    return quote(value, safe="")


def _shape_failure(value: object) -> SourceFailure:
    return SourceFailure(
        ErrorKind.INTERNAL,
        f"{SERVICE}: nieoczekiwany kształt odpowiedzi ({type(value).__name__})",
    )


class TasksClient:
    def __init__(self, http: httpx.AsyncClient, account: GoogleAccount) -> None:
        self._http = http
        self._account = account

    async def _all_pages(self, url: str, params: Mapping[str, str | int]) -> list[dict[str, Any]]:
        """`items` ze wszystkich stron; elementy w kolejności API, bez sprawdzania ich kształtu."""
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            query = dict(params)
            if page_token is not None:
                query["pageToken"] = page_token
            body = await google_json(
                self._http,
                self._account,
                url,
                service=SERVICE,
                scopes=(SCOPE_TASKS,),
                params=query,
            )
            if not isinstance(body, dict):
                raise _shape_failure(body)
            page = body.get("items", [])
            if not isinstance(page, list):
                raise _shape_failure(page)
            items.extend(page)
            next_token = body.get("nextPageToken")
            if next_token is None or next_token == "":
                return items
            if not isinstance(next_token, str):
                raise _shape_failure(next_token)
            page_token = next_token

    async def task_lists(self) -> list[dict[str, Any]]:
        return await self._all_pages(f"{API}/users/@me/lists", {"maxResults": MAX_RESULTS})

    async def tasks(self, list_id: str) -> list[dict[str, Any]]:
        params: dict[str, str | int] = {
            "showCompleted": "false",
            "showHidden": "false",
            "maxResults": MAX_RESULTS,
        }
        return await self._all_pages(f"{API}/lists/{_segment(list_id)}/tasks", params)

    async def patch_task(
        self, list_id: str, task_id: str, body: Mapping[str, Any]
    ) -> httpx.Response:
        """Odpowiedź niesprawdzona: 404 i inne kody klasyfikuje wywołujący."""
        url = f"{API}/lists/{_segment(list_id)}/tasks/{_segment(task_id)}"
        return await google_request(
            self._http,
            self._account,
            "PATCH",
            url,
            service=SERVICE,
            scopes=(SCOPE_TASKS,),
            json=body,
        )
