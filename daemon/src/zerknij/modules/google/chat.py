"""Google Chat (spec §7.7, §9): the client, the `chat` topic and the `chat.open` action.

The `chat` topic counts unread messages from `spaceReadState`. A read checks only the spaces
where something may have changed (new ones, with a changed `lastActiveTime`, or with unread
messages) and takes the rest from the memory of the previous successful read. The memory lives
only in the process: the first read after startup checks the spaces active in the last
`google.chat.lookback_days` days. Spaces muted in Chat (`muteSetting`) count as having no unread
messages.

Per-space client methods return `None` on HTTP 403 or 404 (a space that was left, deleted or
without access), so that one space does not stop the whole topic. The exception is a 403 caused
by a quota limit or a disabled API: it affects all spaces, so it goes through the regular error
classification.

`chat.open` opens the Chat space at the address from the `chat` topic.
"""

import asyncio
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote

import httpx
import structlog
from pydantic import BaseModel, ConfigDict, Field

from zerknij.contracts.browser import UrlOpener
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.clock import TZ, Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus
from zerknij.core.http_errors import json_body
from zerknij.core.new_items import announce_new_items
from zerknij.core.preview import preview
from zerknij.core.seen import SeenStore
from zerknij.core.store import StateStore
from zerknij.core.supervisor import PollingSource
from zerknij.core.topics import ErrorKind
from zerknij.modules.google.account import GoogleAccount
from zerknij.modules.google.auth import SCOPES_CHAT
from zerknij.modules.google.config import ChatConfig
from zerknij.modules.google.http import (
    API_DISABLED_REASONS,
    RATE_LIMIT_REASONS,
    check_google_response,
    error_reasons,
    google_request,
)
from zerknij.platform.launcher import LaunchError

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


MAX_CONCURRENT = 8
MEMBERS_TTL_S = 86400
UNKNOWN = "Nieznany"
# `muteSetting` of a space muted in Chat (spaceNotificationSetting).
MUTED = "MUTED"

Kind = Literal["dm", "group", "space"]
KINDS: dict[str, Kind] = {"DIRECT_MESSAGE": "dm", "GROUP_CHAT": "group"}

_SPACE_NAME = re.compile(r"spaces/([^/\s]{1,200})")
_RFC3339 = re.compile(
    r"(\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?([Zz]|[+-]\d{2}:\d{2})"
)


class ChatLast(BaseModel):
    sender: str
    text: str
    at: datetime


class ChatSpace(BaseModel):
    id: str
    name: str
    kind: Kind
    unread: int
    last: ChatLast | None
    url: str


class ChatData(BaseModel):
    unread_total: int
    spaces: list[ChatSpace]


# --- time ------------------------------------------------------------------------------------


def _parts(value: str) -> tuple[datetime, int]:
    """Whole seconds (UTC) and nanoseconds of an RFC 3339 timestamp; a bad format is
    `ValueError`."""
    match = _RFC3339.fullmatch(value)
    if match is None:
        raise ValueError("zły format czasu")
    zone = match.group(3)
    offset = "+00:00" if zone in ("Z", "z") else zone
    seconds = datetime.fromisoformat(match.group(1).replace("t", "T") + offset)
    return seconds.astimezone(UTC), int((match.group(2) or "").ljust(9, "0"))


def _nanos(value: str) -> int:
    """A moment in nanoseconds: comparison without losing digits below microseconds."""
    seconds, nanos = _parts(value)
    return int(seconds.timestamp()) * 1_000_000_000 + nanos


def _moment(value: str) -> datetime:
    seconds, nanos = _parts(value)
    return (seconds + timedelta(microseconds=nanos // 1000)).astimezone(TZ)


# --- API responses ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Listed:
    id: str
    display_name: str
    kind: Kind
    last_active: str | None


@dataclass(frozen=True)
class _Message:
    name: str
    sender: str
    sender_name: str
    text: str
    at: datetime
    at_ns: int


@dataclass(frozen=True)
class _Member:
    name: str
    display_name: str


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _parse_spaces(raw_spaces: list[Any]) -> list[_Listed]:
    listed: list[_Listed] = []
    for index, raw in enumerate(raw_spaces):
        name = raw.get("name") if isinstance(raw, Mapping) else None
        match = _SPACE_NAME.fullmatch(name) if isinstance(name, str) else None
        if not isinstance(raw, Mapping) or match is None:
            log.warning("chat_space_ignored", index=index)
            continue
        space_id = match.group(1)
        last_active = raw.get("lastActiveTime")
        if last_active is not None:
            try:
                if not isinstance(last_active, str):
                    raise TypeError("lastActiveTime nie jest tekstem")
                _nanos(last_active)
            except (TypeError, ValueError) as exc:
                log.warning("chat_space_bad_time", space=space_id, error=type(exc).__name__)
                last_active = None
        space_type = raw.get("spaceType")
        listed.append(
            _Listed(
                id=space_id,
                display_name=_text(raw.get("displayName")),
                kind=KINDS.get(space_type, "space") if isinstance(space_type, str) else "space",
                last_active=last_active,
            )
        )
    return listed


def _parse_message(raw: object) -> _Message:
    if not isinstance(raw, Mapping):
        raise shape_failure(raw)
    name = raw.get("name")
    sender = raw.get("sender")
    created = raw.get("createTime")
    if not isinstance(name, str) or not name:
        raise shape_failure(name)
    if not isinstance(sender, Mapping):
        raise shape_failure(sender)
    if not isinstance(created, str):
        raise shape_failure(created)
    try:
        at, at_ns = _moment(created), _nanos(created)
    except ValueError:
        raise shape_failure(created) from None
    return _Message(
        name=name,
        sender=_text(sender.get("name")),
        sender_name=_text(sender.get("displayName")).strip(),
        text=_text(raw.get("text")),
        at=at,
        at_ns=at_ns,
    )


def _parse_members(raw_members: list[Any]) -> list[_Member]:
    members: list[_Member] = []
    for raw in raw_members:
        if not isinstance(raw, Mapping):
            raise shape_failure(raw)
        member = raw.get("member")
        if not isinstance(member, Mapping):
            continue  # e.g. Google group membership (`groupMember`)
        members.append(
            _Member(
                name=_text(member.get("name")),
                display_name=_text(member.get("displayName")).strip(),
            )
        )
    return members


# --- memory between reads --------------------------------------------------------------------


@dataclass(frozen=True)
class _Known:
    """A space after its last check: `space` only when there are unread messages."""

    last_active: str | None
    space: ChatSpace | None
    message_ids: tuple[str, ...]

    @property
    def unread(self) -> int:
        return self.space.unread if self.space is not None else 0


def _sort_key(space: ChatSpace) -> float:
    return space.last.at.timestamp() if space.last is not None else float("-inf")


class ChatSource(PollingSource):
    topic = "chat"

    def __init__(
        self,
        client: ChatClient,
        config: ChatConfig,
        clock: Clock,
        *,
        seen: SeenStore,
        events: EventBus,
        max_items: int,
    ) -> None:
        self._client = client
        self._config = config
        self._clock = clock
        self._seen = seen
        self._events = events
        self._max_items = max_items
        self._memory: dict[str, _Known] | None = None
        self._members_cache: dict[str, tuple[float, list[_Member] | None]] = {}

    def interval(self) -> float:
        return self._config.interval_s

    async def poll(self) -> ChatData:
        now = self._clock.now()
        me = await self._client.self_user()
        listed = _parse_spaces(await self._client.list_spaces())
        since = now - timedelta(days=self._config.lookback_days)
        default_read = since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        memory = self._memory
        to_check = [space for space in listed if self._should_check(space, memory, since)]
        results: dict[str, _Known | None] = {}
        semaphore = asyncio.Semaphore(MAX_CONCURRENT)

        async def check(space: _Listed) -> None:
            async with semaphore:
                results[space.id] = await self._check(space, me, default_read)

        try:
            async with asyncio.TaskGroup() as group:
                for space in to_check:
                    group.create_task(check(space))
        except BaseExceptionGroup as failures:
            # The first error (e.g. a SourceFailure from one space) aborts the whole read.
            raise failures.exceptions[0] from None
        # From here on no `await`: memory, topic and events change together.
        fresh: dict[str, _Known] = {}
        for space in listed:
            known = memory.get(space.id) if memory is not None else None
            if space.id in results:
                result = results[space.id]
                if result is not None:
                    fresh[space.id] = result
                elif known is not None:
                    fresh[space.id] = known
            elif known is not None:
                fresh[space.id] = known
            else:
                fresh[space.id] = _Known(space.last_active, None, ())
        self._memory = fresh
        return self._publish(fresh)

    def _should_check(
        self, space: _Listed, memory: dict[str, _Known] | None, since: datetime
    ) -> bool:
        if memory is None:
            return space.last_active is not None and _moment(space.last_active) >= since
        known = memory.get(space.id)
        return known is None or known.last_active != space.last_active or known.unread > 0

    def _publish(self, known: dict[str, _Known]) -> ChatData:
        entries = [
            (entry.space, entry.message_ids)
            for entry in known.values()
            if entry.space is not None and entry.space.unread > 0
        ]
        entries.sort(key=lambda entry: (-_sort_key(entry[0]), entry[0].id))
        spaces = [space for space, _ in entries]
        data = ChatData(
            unread_total=sum(space.unread for space in spaces), spaces=spaces[: self._max_items]
        )
        items = [(message_id, space.name) for space, ids in entries for message_id in ids]
        announce_new_items(self._seen, self._events, self.topic, items)
        return data

    # --- one space ----------------------------------------------------------------------------

    async def _check(self, space: _Listed, me: str, default_read: str) -> _Known | None:
        """State of a space after checking; `None` when the API refused (403/404)."""
        state = await self._client.read_state(space.id)
        if state is None:
            return None
        last_read = state.get("lastReadTime")
        if last_read is None or last_read == "":
            last_read = default_read
        if not isinstance(last_read, str):
            raise shape_failure(last_read)
        try:
            read_ns = _nanos(last_read)
        except ValueError:
            raise shape_failure(last_read) from None
        if space.last_active is not None and _nanos(space.last_active) <= read_ns:
            return _Known(space.last_active, None, ())
        # A muted space counts as having no unread messages, also on a mention. Missing settings
        # (403/404), a missing field and an unknown value all mean: not muted.
        setting = await self._client.notification_setting(space.id)
        if setting is not None and setting.get("muteSetting") == MUTED:
            return _Known(space.last_active, None, ())
        raw_messages = await self._client.unread_messages(space.id, last_read)
        if raw_messages is None:
            return None
        messages = [_parse_message(raw) for raw in raw_messages]
        others = [message for message in messages if message.sender != me]
        if not others:
            return _Known(space.last_active, None, ())
        newest = max(others, key=lambda message: message.at_ns)
        sender = await self._sender_name(space.id, newest)
        chat_space = ChatSpace(
            id=space.id,
            name=await self._space_name(space, me, sender),
            kind=space.kind,
            unread=len(others),
            last=ChatLast(sender=sender, text=preview(newest.text), at=newest.at),
            url=self._url(space),
        )
        return _Known(space.last_active, chat_space, tuple(message.name for message in others))

    def _url(self, space: _Listed) -> str:
        template = self._config.url_dm if space.kind == "dm" else self._config.url_space
        return template.replace("{id}", quote(space.id, safe=""))

    async def _members(self, space_id: str) -> list[_Member] | None:
        """Members from the cache for `MEMBERS_TTL_S`, also when the API refused."""
        now = self._clock.monotonic()
        cached = self._members_cache.get(space_id)
        if cached is not None and now - cached[0] < MEMBERS_TTL_S:
            return cached[1]
        raw = await self._client.members(space_id)
        members = None if raw is None else _parse_members(raw)
        self._members_cache[space_id] = (now, members)
        return members

    async def _sender_name(self, space_id: str, message: _Message) -> str:
        if message.sender_name:
            return preview(message.sender_name)
        for member in await self._members(space_id) or []:
            if member.name == message.sender and member.display_name:
                return preview(member.display_name)
        return UNKNOWN

    async def _space_name(self, space: _Listed, me: str, last_sender: str) -> str:
        if space.display_name.strip():
            return preview(space.display_name)
        if space.kind == "dm":
            for member in await self._members(space.id) or []:
                if member.name != me and member.display_name:
                    return preview(member.display_name)
            return last_sender
        if space.kind == "group":
            names = [
                member.display_name
                for member in await self._members(space.id) or []
                if member.name != me and member.display_name
            ]
            if names:
                return preview(", ".join(names))
        return UNKNOWN


NOT_FOUND = "chat.open: brak przestrzeni o tym id w temacie chat"


class ChatOpenParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=200)


def _space_url(store: StateStore, space_id: str) -> str:
    """Space URL from the topic data, also `stale`; the client does not give the address (spec
    §9).
    """
    state = store.get("chat")
    data = state.data if state is not None else None
    spaces = data.get("spaces") if data is not None else None
    if isinstance(spaces, list):
        for space in spaces:
            if isinstance(space, dict) and space.get("id") == space_id:
                url = space.get("url")
                if isinstance(url, str):
                    return url
    raise ActionError("not_found", NOT_FOUND)


def register_chat_actions(registry: ActionRegistry, store: StateStore, opener: UrlOpener) -> None:
    async def open_space(params: ChatOpenParams) -> dict[str, Any]:
        url = _space_url(store, params.id)
        try:
            await opener.open(url)
        except LaunchError as exc:
            raise ActionError("failed", f"chat.open: {exc}") from exc
        return {}

    registry.register("chat.open", ChatOpenParams, open_space)
