"""Temat `chat` (spec §7.7): nieprzeczytane wiadomości Google Chat ze `spaceReadState`.

Odczyt sprawdza tylko przestrzenie, w których mogło się coś zmienić (nowe, ze zmienionym
`lastActiveTime` albo z nieprzeczytanymi), a resztę bierze z pamięci poprzedniego udanego
odczytu. Pamięć żyje tylko w procesie: pierwszy odczyt po starcie sprawdza przestrzenie aktywne
w ostatnich `chat.lookback_days` dniach. Przestrzenie wyciszone w Chat (`muteSetting`) liczą się
jak bez nieprzeczytanych.
"""

import asyncio
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote

import structlog
from pydantic import BaseModel

from deskstation.config import ChatConfig
from deskstation.core.clock import TZ, Clock
from deskstation.core.events import EventBus
from deskstation.core.seen import SeenStore
from deskstation.core.supervisor import PollingSource
from deskstation.integrations.google_chat import ChatClient, shape_failure
from deskstation.sources.new_items import announce_new_items
from deskstation.sources.preview import preview

log = structlog.get_logger(__name__)

MAX_CONCURRENT = 8
MEMBERS_TTL_S = 86400
UNKNOWN = "Nieznany"
# `muteSetting` przestrzeni wyciszonej w Chat (spaceNotificationSetting).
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


# --- czas ------------------------------------------------------------------------------------


def _parts(value: str) -> tuple[datetime, int]:
    """Pełne sekundy (UTC) i nanosekundy znacznika RFC 3339; zły format to `ValueError`."""
    match = _RFC3339.fullmatch(value)
    if match is None:
        raise ValueError("zły format czasu")
    zone = match.group(3)
    offset = "+00:00" if zone in ("Z", "z") else zone
    seconds = datetime.fromisoformat(match.group(1).replace("t", "T") + offset)
    return seconds.astimezone(UTC), int((match.group(2) or "").ljust(9, "0"))


def _nanos(value: str) -> int:
    """Chwila w nanosekundach: porównanie bez gubienia cyfr po mikrosekundach."""
    seconds, nanos = _parts(value)
    return int(seconds.timestamp()) * 1_000_000_000 + nanos


def _moment(value: str) -> datetime:
    seconds, nanos = _parts(value)
    return (seconds + timedelta(microseconds=nanos // 1000)).astimezone(TZ)


# --- odpowiedzi API --------------------------------------------------------------------------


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
            continue  # np. członkostwo grupy Google (`groupMember`)
        members.append(
            _Member(
                name=_text(member.get("name")),
                display_name=_text(member.get("displayName")).strip(),
            )
        )
    return members


# --- pamięć między odczytami -----------------------------------------------------------------


@dataclass(frozen=True)
class _Known:
    """Przestrzeń po ostatnim sprawdzeniu: `space` tylko przy nieprzeczytanych."""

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
            # Pierwszy błąd (np. SourceFailure z jednej przestrzeni) przerywa cały odczyt.
            raise failures.exceptions[0] from None
        # Od tego miejsca bez `await`: pamięć, temat i zdarzenia zmieniają się razem.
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

    # --- jedna przestrzeń ---------------------------------------------------------------------

    async def _check(self, space: _Listed, me: str, default_read: str) -> _Known | None:
        """Stan przestrzeni po sprawdzeniu; `None`, gdy API odmówiło (403/404)."""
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
        # Wyciszona przestrzeń jest jak bez nieprzeczytanych, także przy wzmiance. Brak ustawień
        # (403/404), brak pola i nieznana wartość znaczą: niewyciszona.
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
        """Członkowie z pamięci podręcznej na `MEMBERS_TTL_S`, także gdy API odmówiło."""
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
