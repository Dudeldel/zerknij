"""Google Chat client (spec §7.7): spaces, read state, messages and members.

Per-space methods return `None` on HTTP 403 or 404 (a space that was left, deleted or without
access), so that one space does not stop the whole topic. The exception is a 403 caused by a
quota limit or a disabled API: it affects all spaces, so it goes through the regular error
classification.
"""

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import httpx
import structlog

from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.integrations.google_account import GoogleAccount
from zerknij.integrations.google_auth import SCOPES_CHAT
from zerknij.integrations.google_http import (
    API_DISABLED_REASONS,
    RATE_LIMIT_REASONS,
    check_google_response,
    error_reasons,
    google_request,
)
from zerknij.integrations.http_errors import json_body

log = structlog.get_logger(__name__)

API = "https://chat.googleapis.com/v1"
SERVICE = "Google Chat"
PAGE_SIZE = 1000
MESSAGES_PAGE_SIZE = 25
SPACES_FIELDS = "spaces(name,displayName,spaceType,lastActiveTime),nextPageToken"
ORDER_BY = "createTime desc"
NO_CHAT_APP = f"{SERVICE}: HTTP 404 (brak konfiguracji Chat App w Google Cloud, zob. docs/setup.md)"

_SKIPPABLE = frozenset({403, 404})
_GLOBAL_403_REASONS = RATE_LIMIT_REASONS | API_DISABLED_REASONS


def shape_failure(value: object) -> SourceFailure:
    """Unexpected response shape; the message has only the class name of the value."""
    return SourceFailure(
        ErrorKind.INTERNAL,
        f"{SERVICE}: nieoczekiwany kształt odpowiedzi ({type(value).__name__})",
    )


def _segment(value: str) -> str:
    return quote(value, safe="")


def _items(body: Mapping[str, Any], key: str) -> list[Any]:
    items = body.get(key, [])
    if not isinstance(items, list):
        raise shape_failure(items)
    return items


def _next_token(body: Mapping[str, Any]) -> str | None:
    token = body.get("nextPageToken")
    if token is None or token == "":
        return None
    if not isinstance(token, str):
        raise shape_failure(token)
    return token


class ChatClient:
    def __init__(self, http: httpx.AsyncClient, account: GoogleAccount) -> None:
        self._http = http
        self._account = account

    async def self_user(self) -> str:
        """Our user in Chat (`users/{sub}`), like `sender.name` of own messages."""
        await self._account.access_token(SCOPES_CHAT)
        return f"users/{self._account.sub}"

    async def _get(self, url: str, params: Mapping[str, str | int] | None) -> httpx.Response:
        return await google_request(
            self._http,
            self._account,
            "GET",
            url,
            service=SERVICE,
            scopes=SCOPES_CHAT,
            params=params,
        )

    def _body(self, response: httpx.Response) -> dict[str, Any]:
        check_google_response(response, SERVICE, self._account.name)
        body = json_body(response, SERVICE)
        if not isinstance(body, dict):
            raise shape_failure(body)
        return body

    async def _space_get(
        self, space_id: str, url: str, params: Mapping[str, str | int] | None = None
    ) -> dict[str, Any] | None:
        response = await self._get(url, params)
        code = response.status_code
        if code in _SKIPPABLE and not (
            code == 403 and error_reasons(response) & _GLOBAL_403_REASONS
        ):
            log.warning("chat_space_skipped", space=space_id, status=code)
            return None
        return self._body(response)

    async def list_spaces(self) -> list[dict[str, Any]]:
        spaces: list[dict[str, Any]] = []
        params: dict[str, str | int] = {"pageSize": PAGE_SIZE, "fields": SPACES_FIELDS}
        while True:
            response = await self._get(f"{API}/spaces", params)
            if response.status_code == 404:
                log.warning("chat_no_app", status=404)
                raise SourceFailure(ErrorKind.CONFIG, NO_CHAT_APP)
            body = self._body(response)
            spaces.extend(_items(body, "spaces"))
            token = _next_token(body)
            if token is None:
                return spaces
            params = {**params, "pageToken": token}

    async def read_state(self, space_id: str) -> dict[str, Any] | None:
        url = f"{API}/users/me/spaces/{_segment(space_id)}/spaceReadState"
        return await self._space_get(space_id, url)

    async def notification_setting(self, space_id: str) -> dict[str, Any] | None:
        """Space notification settings (`muteSetting`); `None` on 403/404."""
        url = f"{API}/users/me/spaces/{_segment(space_id)}/spaceNotificationSetting"
        return await self._space_get(space_id, url)

    async def unread_messages(
        self, space_id: str, last_read_time: str
    ) -> list[dict[str, Any]] | None:
        """One page of messages after `last_read_time`, newest first.

        `last_read_time` goes into the filter literally (e.g. with nanoseconds): after rounding, the
        last read message would count as unread.
        """
        params: dict[str, str | int] = {
            "filter": f'createTime > "{last_read_time}"',
            "orderBy": ORDER_BY,
            "pageSize": MESSAGES_PAGE_SIZE,
        }
        url = f"{API}/spaces/{_segment(space_id)}/messages"
        body = await self._space_get(space_id, url, params)
        return None if body is None else _items(body, "messages")

    async def members(self, space_id: str) -> list[dict[str, Any]] | None:
        url = f"{API}/spaces/{_segment(space_id)}/members"
        members: list[dict[str, Any]] = []
        params: dict[str, str | int] = {"pageSize": PAGE_SIZE}
        while True:
            body = await self._space_get(space_id, url, params)
            if body is None:
                return None
            members.extend(_items(body, "memberships"))
            token = _next_token(body)
            if token is None:
                return members
            params = {**params, "pageToken": token}
