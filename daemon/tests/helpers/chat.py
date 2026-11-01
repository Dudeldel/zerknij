"""Google Chat API stand-in on `respx` and builders of spaces, messages and members for tests."""

import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
import respx

from zerknij.modules.google.chat import API

ME_SUB = "1000000001"
ME = f"users/{ME_SUB}"
SECRET = "SEKRET-TRESC"
FIXTURES = Path(__file__).parent.parent / "fixtures" / "google_chat"

_FILTER = re.compile(r'createTime > "(.+)"')
_FRACTION = re.compile(r"\.(\d+)")


def iso(moment: datetime) -> str:
    """Time as in the Chat API: UTC with microseconds and `Z`."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def ns(value: str) -> int:
    """Nanoseconds since the epoch from an RFC 3339 UTC string (`Z`), any fraction length."""
    fraction = _FRACTION.search(value)
    digits = fraction.group(1) if fraction else ""
    base = datetime.fromisoformat(_FRACTION.sub("", value).replace("Z", "+00:00"))
    return int(base.timestamp()) * 1_000_000_000 + int(digits.ljust(9, "0")[:9])


def space(
    space_id: str,
    active: datetime | None,
    *,
    kind: str | None = "SPACE",
    name: str | None = None,
) -> dict[str, Any]:
    raw: dict[str, Any] = {"name": f"spaces/{space_id}"}
    if name is not None:
        raw["displayName"] = name
    if kind is not None:
        raw["spaceType"] = kind
    if active is not None:
        raw["lastActiveTime"] = iso(active)
    return raw


def message(
    space_id: str,
    message_id: str,
    at: datetime,
    *,
    sender: str = "users/2",
    sender_name: str | None = "Nadawca",
    text: str | None = "Treść wiadomości",
) -> dict[str, Any]:
    """A message shaped like the recording (`space-*-recent.json`)."""
    sender_raw: dict[str, Any] = {"name": sender, "avatarUrl": "x", "type": "HUMAN"}
    if sender_name is not None:
        sender_raw["displayName"] = sender_name
    raw: dict[str, Any] = {
        "name": f"spaces/{space_id}/messages/{message_id}",
        "sender": sender_raw,
        "createTime": iso(at),
        "thread": {"name": f"spaces/{space_id}/threads/T{message_id}"},
        "space": {"name": f"spaces/{space_id}"},
        "markupSyntax": "x",
    }
    if text is not None:
        raw.update(text=text, argumentText=text, formattedText=text)
    return raw


def membership(space_id: str, user: str, display_name: str | None) -> dict[str, Any]:
    """A membership shaped like the recording (`space-*-members.json`)."""
    member: dict[str, Any] = {"name": user, "avatarUrl": "x", "type": "HUMAN"}
    if display_name is not None:
        member["displayName"] = display_name
    return {
        "name": f"spaces/{space_id}/members/{user.removeprefix('users/')}",
        "state": "JOINED",
        "member": member,
        "createTime": "2026-01-12T20:14:53.973126Z",
        "role": "ROLE_MEMBER",
    }


def load_fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _error(status: int) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": status, "message": SECRET}})


class FakeChatApi:
    """In-memory Chat API: spaces, read states, messages and members.

    `messages` returns, like the real API, messages with `createTime` after the filter, newest
    first, at most `pageSize`. `errors[(kind, id)]` is the error code for one space, where
    kind is `readstate`, `notification`, `messages` or `members`; `errors[("spaces", "")]`
    for the list. `notification_settings[id]` is the `spaceNotificationSetting` body (default `{}`).
    """

    def __init__(self) -> None:
        self.spaces: list[dict[str, Any]] = []
        self.read_states: dict[str, dict[str, Any]] = {}
        self.messages: dict[str, list[dict[str, Any]]] = {}
        self.members: dict[str, list[dict[str, Any]]] = {}
        self.notification_settings: dict[str, dict[str, Any]] = {}
        # `messages` response given verbatim, without filtering (e.g. a message with a bad time).
        self.raw_messages: dict[str, list[dict[str, Any]]] = {}
        self.errors: dict[tuple[str, str], int] = {}
        self.requests: list[httpx.Request] = []
        self.delay_s = 0.0
        self.in_flight = 0
        self.max_in_flight = 0

    def install(self, router: respx.MockRouter) -> None:
        router.route(host="chat.googleapis.com").mock(side_effect=self._handle)

    def add_space(
        self,
        raw: dict[str, Any],
        *,
        last_read: str | None = None,
        messages: list[dict[str, Any]] | None = None,
        members: list[dict[str, Any]] | None = None,
    ) -> str:
        space_id = str(raw["name"]).removeprefix("spaces/")
        self.spaces.append(raw)
        state: dict[str, Any] = {"name": f"{ME}/spaces/{space_id}/spaceReadState"}
        if last_read is not None:
            state["lastReadTime"] = last_read
        self.read_states[space_id] = state
        self.messages[space_id] = list(messages or [])
        self.members[space_id] = list(members or [])
        return space_id

    def set_active(self, space_id: str, active: datetime) -> None:
        for raw in self.spaces:
            if raw["name"] == f"spaces/{space_id}":
                raw["lastActiveTime"] = iso(active)

    def calls(self, kind: str, space_id: str | None = None) -> list[httpx.Request]:
        """Queries of the given kind
        (`spaces`, `readstate`, `notification`, `messages`, `members`)."""
        return [
            request
            for request in self.requests
            if self._route(request)[0] == kind
            and (space_id is None or self._route(request)[1] == space_id)
        ]

    def space_calls(self) -> list[tuple[str, str]]:
        """(kind, id) of queries for one space, in order."""
        routes = [self._route(request) for request in self.requests]
        return [route for route in routes if route[0] != "spaces"]

    def reset_requests(self) -> None:
        self.requests.clear()

    @staticmethod
    def _route(request: httpx.Request) -> tuple[str, str]:
        path = unquote(request.url.path).removeprefix(httpx.URL(API).path)
        if path == "/spaces":
            return ("spaces", "")
        if match := re.fullmatch(r"/users/me/spaces/([^/]+)/spaceReadState", path):
            return ("readstate", match.group(1))
        if match := re.fullmatch(r"/users/me/spaces/([^/]+)/spaceNotificationSetting", path):
            return ("notification", match.group(1))
        if match := re.fullmatch(r"/spaces/([^/]+)/(messages|members)", path):
            return (match.group(2), match.group(1))
        raise AssertionError(f"unexpected query {path}")

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
            return self._respond(request)
        finally:
            self.in_flight -= 1

    def _respond(self, request: httpx.Request) -> httpx.Response:
        kind, space_id = self._route(request)
        status = self.errors.get((kind, space_id))
        if status is not None:
            return _error(status)
        if kind == "spaces":
            return httpx.Response(200, json={"spaces": self.spaces})
        if kind == "readstate":
            return httpx.Response(200, json=self.read_states[space_id])
        if kind == "notification":
            return httpx.Response(200, json=self.notification_settings.get(space_id, {}))
        if kind == "members":
            members = self.members[space_id]
            return httpx.Response(200, json={"memberships": members} if members else {})
        if space_id in self.raw_messages:
            return httpx.Response(200, json={"messages": self.raw_messages[space_id]})
        match = _FILTER.fullmatch(request.url.params["filter"])
        assert match is not None
        after = ns(match.group(1))
        newer = [raw for raw in self.messages[space_id] if ns(raw["createTime"]) > after]
        newer.sort(key=lambda raw: ns(raw["createTime"]), reverse=True)
        page = newer[: int(request.url.params["pageSize"])]
        return httpx.Response(200, json={"messages": page} if page else {})
