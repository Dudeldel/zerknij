import json
import sqlite3
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from tests.helpers.chat import (
    ME,
    ME_SUB,
    SECRET,
    FakeChatApi,
    iso,
    load_fixture,
    membership,
    message,
    space,
)
from tests.helpers.clock import FakeClock
from tests.helpers.google import MASKING, FakeRefresh, token_info
from zerknij.catalog import full_catalog
from zerknij.core.clock import TZ
from zerknij.core.db import Database
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus, EventSubscription
from zerknij.core.privacy import PrivacyGate
from zerknij.core.seen import SeenStore
from zerknij.core.topics import ErrorKind, TopicState, TopicStatus
from zerknij.modules.google.account import GoogleAccount
from zerknij.modules.google.auth import SCOPES_CHAT, SCOPES_IDENTITY, write_token_file
from zerknij.modules.google.chat import (
    MAX_CONCURRENT,
    MEMBERS_TTL_S,
    MUTED,
    ChatClient,
    ChatData,
    ChatLast,
    ChatSource,
    ChatSpace,
)
from zerknij.modules.google.config import ChatConfig

NOW = datetime(2026, 9, 29, 10, 20, 6, tzinfo=TZ)
END = "test.end"
SPACES_FIELDS = "spaces(name,displayName,spaceType,lastActiveTime),nextPageToken"


def ago(**delta: float) -> datetime:
    return NOW - timedelta(**delta)


class BrokenSeen(SeenStore):
    def __init__(self) -> None:
        super().__init__(Database(None))

    def diff(self, topic: str, current_ids: list[str]) -> list[str]:
        raise sqlite3.OperationalError("database is locked")


@dataclass
class Env:
    api: FakeChatApi
    source: ChatSource
    clock: FakeClock
    bus: EventBus
    events: EventSubscription

    async def delivered(self) -> list[dict[str, Any]]:
        """Data of the `new_item` events emitted so far."""
        self.bus.emit(END, {})
        received: list[dict[str, Any]] = []
        while (event := await self.events.next()).kind != END:
            assert event.kind == "new_item"
            received.append(event.data)
        return received


Make = Callable[..., Env]


@pytest.fixture
def account(tmp_path: Path) -> GoogleAccount:
    path = tmp_path / "google" / "token-work.json"
    write_token_file(path, token_info(scopes=sorted([*SCOPES_IDENTITY, *SCOPES_CHAT]), sub=ME_SUB))
    return GoogleAccount("work", "a@example.com", path, **MASKING, refresh=FakeRefresh())


@pytest.fixture
async def make(account: GoogleAccount, respx_mock: respx.MockRouter) -> AsyncIterator[Make]:
    async with httpx.AsyncClient() as http:

        def build(
            api: FakeChatApi,
            *,
            now: datetime = NOW,
            max_items: int = 20,
            seen: SeenStore | None = None,
            config: ChatConfig | None = None,
        ) -> Env:
            api.install(respx_mock)
            clock = FakeClock(now)
            bus = EventBus(clock)
            source = ChatSource(
                ChatClient(http, account),
                config or ChatConfig(),
                clock,
                seen=seen if seen is not None else SeenStore(Database(None)),
                events=bus,
                max_items=max_items,
            )
            return Env(api, source, clock, bus, bus.subscribe())

        yield build


def by_id(data: ChatData) -> dict[str, ChatSpace]:
    return {item.id: item for item in data.spaces}


# --- recording -------------------------------------------------------------------------------

RECORDED_NOW = datetime(2082, 10, 6, 20, 0, tzinfo=UTC).astimezone(TZ)


def recorded_api(*, with_unread: bool) -> tuple[FakeChatApi, dict[str, int]]:
    """Fake from the recording; `with_unread` rewinds `lastReadTime`, so `recent` are unread.

    The recording has no unread messages (decision 3 of 2026-10-02), so cases with them are built
    from the message shape in `space-*-recent.json`. Also returns the count of others' messages
    per id.
    """
    api = FakeChatApi()
    api.spaces = load_fixture("spaces.json")["spaces"]
    for raw in api.spaces:
        space_id = raw["name"].removeprefix("spaces/")
        state = {"name": f"{ME}/spaces/{space_id}/spaceReadState"}
        if "lastActiveTime" in raw:
            state["lastReadTime"] = raw["lastActiveTime"]
        api.read_states[space_id] = state
        api.messages[space_id] = []
        api.members[space_id] = []
    expected: dict[str, int] = {}
    for number in range(1, 7):
        state = load_fixture(f"space-{number}-readstate.json")
        space_id = state["name"].split("/")[3]
        recent = load_fixture(f"space-{number}-recent.json")["messages"]
        api.members[space_id] = load_fixture(f"space-{number}-members.json")["memberships"]
        if with_unread:
            api.read_states[space_id] = {**state, "lastReadTime": "2000-01-01T00:00:00Z"}
            api.messages[space_id] = recent
        else:
            api.read_states[space_id] = state
            api.messages[space_id] = load_fixture(f"space-{number}-unread.json").get("messages", [])
        expected[space_id] = sum(1 for m in recent if m["sender"]["name"] != ME)
    return api, expected


def test_recording_me_is_users_sub() -> None:
    assert load_fixture("me.json") == {"user": ME}


async def test_recording_as_recorded_has_no_unread(make: Make) -> None:
    api, _ = recorded_api(with_unread=False)
    env = make(api, now=RECORDED_NOW)
    data = await env.source.poll()
    assert data == ChatData(unread_total=0, spaces=[])
    assert api.calls("messages") == []
    checked = {request.url.path.split("/")[5] for request in api.calls("readstate")}
    week_ago = RECORDED_NOW - timedelta(days=7)
    expected = {
        raw["name"].removeprefix("spaces/")
        for raw in api.spaces
        if datetime.fromisoformat(raw["lastActiveTime"]) >= week_ago
    }
    assert checked == expected
    assert len(checked) < len(api.spaces)


async def test_recording_with_unread_builds_valid_topic(make: Make) -> None:
    api, expected = recorded_api(with_unread=True)
    env = make(api, now=RECORDED_NOW)
    data = await env.source.poll()
    ChatData.model_validate(data.model_dump(mode="json"))
    spaces = by_id(data)
    assert {item.id: item.unread for item in data.spaces} == expected
    assert data.unread_total == sum(expected.values()) == 59 - 14
    for item in data.spaces:
        assert item.last is not None
        assert item.last.sender and item.last.sender != "Nieznany"
        assert item.name and item.name != "Nieznany"
        assert item.url.startswith("https://chat.google.com/")
    dm = spaces["SPACE0001"]
    assert dm.kind == "dm"
    assert dm.name == "Osoba 1"
    assert dm.url == "https://chat.google.com/app/chat/SPACE0001"
    group = spaces["SPACE0006"]
    assert group.kind == "group"
    others = [
        m["member"]["displayName"] for m in api.members["SPACE0006"] if m["member"]["name"] != ME
    ]
    assert group.name == ", ".join(others)
    assert spaces["SPACE0002"].name == "Przestrzeń 1"
    assert spaces["SPACE0002"].url == "https://chat.google.com/app/chat/SPACE0002"
    # All senders in the recording have a `displayName`: members only for DMs and unnamed groups.
    assert {request.url.path.split("/")[3] for request in api.calls("members")} == {
        "SPACE0001",
        "SPACE0006",
    }


async def test_recording_own_messages_are_not_last(make: Make) -> None:
    api, _ = recorded_api(with_unread=True)
    env = make(api, now=RECORDED_NOW)
    data = await env.source.poll()
    # In SPACE0006 the newest message from others is MSG0053; ours are below it in the recording.
    newest_other = next(m for m in api.messages["SPACE0006"] if m["sender"]["name"] != ME)
    group = by_id(data)["SPACE0006"]
    assert group.last is not None
    assert group.last.sender == newest_other["sender"]["displayName"]
    assert group.last.at == datetime.fromisoformat(newest_other["createTime"]).astimezone(TZ)


# --- first read ------------------------------------------------------------------------------


def first_poll_api() -> FakeChatApi:
    api = FakeChatApi()
    api.add_space(
        space("A", ago(days=2), name="Zespół"),
        last_read=iso(ago(days=3)),
        messages=[
            message("A", "M1", ago(days=2, hours=1), text="Pierwsza\n\n  wiadomość"),
            message("A", "M2", ago(days=2), sender=ME, sender_name="Ja", text="Moja"),
        ],
    )
    api.add_space(
        space("D", ago(days=1), kind="DIRECT_MESSAGE"),
        last_read=iso(ago(days=2)),
        messages=[message("D", "M3", ago(days=1), sender="users/7", sender_name="Ola")],
        members=[membership("D", ME, "Ja"), membership("D", "users/7", "Ola K.")],
    )
    api.add_space(
        space("OLD", ago(days=10), name="Stara"),
        last_read=iso(ago(days=11)),
        messages=[message("OLD", "M4", ago(days=10))],
    )
    return api


async def test_first_poll_checks_only_recently_active_spaces(make: Make) -> None:
    api = first_poll_api()
    env = make(api)
    data = await env.source.poll()
    assert api.calls("readstate", "OLD") == []
    assert api.calls("messages", "OLD") == []
    assert set(by_id(data)) == {"A", "D"}
    assert data.unread_total == 2


async def test_first_poll_requests_have_exact_params(make: Make) -> None:
    api = first_poll_api()
    env = make(api)
    await env.source.poll()
    (spaces_request,) = api.calls("spaces")
    assert dict(spaces_request.url.params) == {"pageSize": "1000", "fields": SPACES_FIELDS}
    for request in api.calls("readstate"):
        assert request.url.params == httpx.QueryParams()
    (messages_a,) = api.calls("messages", "A")
    assert dict(messages_a.url.params) == {
        "filter": f'createTime > "{api.read_states["A"]["lastReadTime"]}"',
        "orderBy": "createTime desc",
        "pageSize": "25",
    }
    (members_d,) = api.calls("members", "D")
    assert dict(members_d.url.params) == {"pageSize": "1000"}
    assert api.calls("members", "A") == []


async def test_first_poll_maps_spaces_and_skips_own_messages(make: Make) -> None:
    api = first_poll_api()
    env = make(api)
    spaces = by_id(await env.source.poll())
    assert spaces["A"] == ChatSpace(
        id="A",
        name="Zespół",
        kind="space",
        unread=1,
        last=ChatLast(sender="Nadawca", text="Pierwsza wiadomość", at=ago(days=2, hours=1)),
        url="https://chat.google.com/app/chat/A",
    )
    assert spaces["D"].kind == "dm"
    assert spaces["D"].name == "Ola K."
    assert spaces["D"].url == "https://chat.google.com/app/chat/D"
    last = spaces["D"].last
    assert last is not None
    assert last.at.tzinfo is not None
    assert last.at.utcoffset() == timedelta(hours=2)


async def test_space_kinds_names_and_urls(make: Make) -> None:
    api = FakeChatApi()
    for space_id, kind in (("G", "GROUP_CHAT"), ("N", None), ("X", "OTHER")):
        api.add_space(
            space(space_id, ago(hours=1), kind=kind, name="Nazwa"),
            messages=[message(space_id, "M", ago(minutes=30))],
        )
    api.spaces.append({"name": "bez-prefiksu", "lastActiveTime": iso(ago(hours=1))})
    api.spaces.append({"displayName": "bez nazwy"})
    env = make(
        api,
        config=ChatConfig(
            url_space="https://chat.example.com/r/{id}?a=1", url_dm="https://x/dm/{id}"
        ),
    )
    spaces = by_id(await env.source.poll())
    assert {key: value.kind for key, value in spaces.items()} == {
        "G": "group",
        "N": "space",
        "X": "space",
    }
    assert spaces["G"].url == "https://chat.example.com/r/G?a=1"


async def test_url_quotes_space_id(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(
        space("a?b{id}", ago(hours=1), name="N"), messages=[message("a?b{id}", "M", ago(hours=1))]
    )
    env = make(api)
    (item,) = (await env.source.poll()).spaces
    assert item.url == "https://chat.google.com/app/chat/a%3Fb%7Bid%7D"


# --- subsequent reads ------------------------------------------------------------------------


def three_space_api() -> FakeChatApi:
    api = FakeChatApi()
    for number, space_id in enumerate(("A", "B", "C"), start=1):
        api.add_space(
            space(space_id, ago(hours=number), name=f"Przestrzeń {space_id}"),
            last_read=iso(ago(days=1)),
            messages=[message(space_id, f"M{space_id}", ago(hours=number))],
        )
    api.add_space(space("R", ago(hours=5), name="Przeczytana"), last_read=iso(ago(hours=5)))
    return api


async def test_second_poll_without_changes_makes_no_space_requests(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(space("R", ago(hours=5), name="Przeczytana"), last_read=iso(ago(hours=5)))
    api.add_space(space("OLD", ago(days=20), name="Stara"))
    env = make(api)
    await env.source.poll()
    api.requests.clear()
    data = await env.source.poll()
    assert api.space_calls() == []
    assert len(api.calls("spaces")) == 1
    assert data == ChatData(unread_total=0, spaces=[])


async def test_second_poll_checks_only_changed_space(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(space("R", ago(hours=5), name="R"), last_read=iso(ago(hours=5)))
    api.add_space(space("S", ago(hours=6), name="S"), last_read=iso(ago(hours=6)))
    api.add_space(space("OLD", ago(days=20), name="Stara"), last_read=iso(ago(days=21)))
    env = make(api)
    await env.source.poll()
    api.requests.clear()
    api.set_active("OLD", ago(minutes=1))
    api.messages["OLD"] = [message("OLD", "N1", ago(minutes=1))]
    data = await env.source.poll()
    assert {space_id for _, space_id in api.space_calls()} == {"OLD"}
    assert [item.id for item in data.spaces] == ["OLD"]


async def test_space_with_unread_is_rechecked_and_drops_when_read_elsewhere(make: Make) -> None:
    api = three_space_api()
    env = make(api)
    first = await env.source.poll()
    assert first.unread_total == 3
    api.requests.clear()
    api.read_states["B"]["lastReadTime"] = api.spaces[1]["lastActiveTime"]
    second = await env.source.poll()
    assert {space_id for _, space_id in api.space_calls()} == {"A", "B", "C"}
    assert set(by_id(second)) == {"A", "C"}
    assert second.unread_total == 2


async def test_new_space_after_first_poll_is_checked(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(space("R", ago(hours=5), name="R"), last_read=iso(ago(hours=5)))
    env = make(api)
    await env.source.poll()
    api.requests.clear()
    api.add_space(
        space("NEW", ago(days=20), name="Nowa"),
        last_read=iso(ago(days=21)),
        messages=[message("NEW", "M", ago(days=20))],
    )
    data = await env.source.poll()
    assert {space_id for _, space_id in api.space_calls()} == {"NEW"}
    assert [item.id for item in data.spaces] == ["NEW"]


async def test_last_read_time_with_nanoseconds_goes_to_filter_verbatim(make: Make) -> None:
    api = FakeChatApi()
    raw_last_read = "2026-09-29T08:00:00.123456789Z"
    api.add_space(
        space("A", ago(minutes=5), name="A"),
        last_read=raw_last_read,
        messages=[message("A", "M", ago(minutes=5))],
    )
    env = make(api)
    await env.source.poll()
    (request,) = api.calls("messages", "A")
    assert request.url.params["filter"] == 'createTime > "2026-09-29T08:00:00.123456789Z"'


async def test_last_read_equal_to_last_active_with_nanoseconds_is_read(make: Make) -> None:
    api = FakeChatApi()
    api.add_space({"name": "spaces/A", "lastActiveTime": "2026-09-29T08:00:00.123456789Z"})
    api.read_states["A"]["lastReadTime"] = "2026-09-29T08:00:00.123456789Z"
    api.add_space({"name": "spaces/B", "lastActiveTime": "2026-09-29T08:00:00.123456790Z"})
    api.read_states["B"]["lastReadTime"] = "2026-09-29T08:00:00.123456789Z"
    env = make(api)
    await env.source.poll()
    assert api.calls("messages", "A") == []
    assert len(api.calls("messages", "B")) == 1


@pytest.mark.parametrize("last_read", [None, ""])
async def test_missing_last_read_time_uses_lookback(make: Make, last_read: str | None) -> None:
    api = FakeChatApi()
    api.add_space(space("A", ago(minutes=5), name="A"))
    if last_read is not None:
        api.read_states["A"]["lastReadTime"] = last_read
    env = make(api)
    await env.source.poll()
    (request,) = api.calls("messages", "A")
    # NOW is 10:20:06 in Warsaw (UTC+2), minus 7 days.
    assert request.url.params["filter"] == 'createTime > "2026-09-22T08:20:06Z"'


async def test_unread_is_capped_by_one_page_of_25(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(
        space("A", ago(minutes=1), name="A"),
        last_read=iso(ago(days=1)),
        messages=[message("A", f"M{i:02d}", ago(minutes=60 - i)) for i in range(30)],
    )
    env = make(api)
    data = await env.source.poll()
    assert data.spaces[0].unread == 25
    assert data.unread_total == 25


# --- names -----------------------------------------------------------------------------------


async def test_sender_without_name_takes_member_name_cached_for_24h(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(
        space("A", ago(minutes=1), name="A"),
        last_read=iso(ago(days=1)),
        messages=[message("A", "M", ago(minutes=1), sender="users/5", sender_name="")],
        members=[membership("A", "users/5", "Osoba z listy")],
    )
    env = make(api)
    data = await env.source.poll()
    assert data.spaces[0].last is not None
    assert data.spaces[0].last.sender == "Osoba z listy"
    assert len(api.calls("members", "A")) == 1
    env.clock.advance(3600)
    await env.source.poll()
    assert len(api.calls("messages", "A")) == 2
    assert len(api.calls("members", "A")) == 1
    env.clock.advance(MEMBERS_TTL_S - 3600 + 1)
    await env.source.poll()
    assert len(api.calls("members", "A")) == 2


async def test_member_lookup_failure_is_cached_too(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(
        space("A", ago(minutes=1), name="A"),
        last_read=iso(ago(days=1)),
        messages=[message("A", "M", ago(minutes=1), sender_name=None)],
    )
    api.errors[("members", "A")] = 403
    env = make(api)
    data = await env.source.poll()
    assert data.spaces[0].last is not None
    assert data.spaces[0].last.sender == "Nieznany"
    await env.source.poll()
    assert len(api.calls("members", "A")) == 1


async def test_sender_unknown_everywhere(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(
        space("A", ago(minutes=1), name="A"),
        last_read=iso(ago(days=1)),
        messages=[message("A", "M", ago(minutes=1), sender="users/5", sender_name=None)],
        members=[membership("A", "users/6", "Ktoś inny"), membership("A", "users/5", "")],
    )
    env = make(api)
    data = await env.source.poll()
    assert data.spaces[0].last is not None
    assert data.spaces[0].last.sender == "Nieznany"


async def test_dm_name_is_the_other_person(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(
        space("D", ago(minutes=1), kind="DIRECT_MESSAGE"),
        last_read=iso(ago(days=1)),
        messages=[message("D", "M", ago(minutes=1), sender="users/9", sender_name="Ewa")],
        members=[membership("D", ME, "Ja"), membership("D", "users/9", "Ewa Nowak")],
    )
    env = make(api)
    (item,) = (await env.source.poll()).spaces
    assert item.name == "Ewa Nowak"


async def test_dm_without_members_takes_last_sender(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(
        space("D", ago(minutes=1), kind="DIRECT_MESSAGE"),
        last_read=iso(ago(days=1)),
        messages=[message("D", "M", ago(minutes=1), sender="users/9", sender_name="Ewa")],
    )
    api.errors[("members", "D")] = 404
    env = make(api)
    (item,) = (await env.source.poll()).spaces
    assert item.name == "Ewa"


async def test_dm_without_any_name_is_unknown(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(
        space("D", ago(minutes=1), kind="DIRECT_MESSAGE"),
        last_read=iso(ago(days=1)),
        messages=[message("D", "M", ago(minutes=1), sender="users/9", sender_name=None)],
        members=[membership("D", ME, "Ja")],
    )
    env = make(api)
    (item,) = (await env.source.poll()).spaces
    assert item.name == "Nieznany"


async def test_group_without_name_joins_other_members(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(
        space("G", ago(minutes=1), kind="GROUP_CHAT"),
        last_read=iso(ago(days=1)),
        messages=[message("G", "M", ago(minutes=1), sender="users/1")],
        members=[
            membership("G", "users/1", "Osoba 1"),
            membership("G", ME, "Ja"),
            membership("G", "users/2", "Osoba 2"),
        ],
    )
    env = make(api)
    (item,) = (await env.source.poll()).spaces
    assert item.name == "Osoba 1, Osoba 2"


async def test_group_name_from_many_members_is_a_preview(make: Make) -> None:
    api = FakeChatApi()
    members = [membership("G", f"users/{i}", f"Osoba numer {i:03d}") for i in range(30)]
    api.add_space(
        space("G", ago(minutes=1), kind="GROUP_CHAT"),
        last_read=iso(ago(days=1)),
        messages=[message("G", "M", ago(minutes=1), sender="users/1")],
        members=members,
    )
    env = make(api)
    (item,) = (await env.source.poll()).spaces
    assert len(item.name) == 140
    assert item.name.startswith("Osoba numer 000, Osoba numer 001")
    assert item.name.endswith("…")


async def test_space_without_name_is_unknown(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(
        space("S", ago(minutes=1)),
        last_read=iso(ago(days=1)),
        messages=[message("S", "M", ago(minutes=1))],
    )
    env = make(api)
    (item,) = (await env.source.poll()).spaces
    assert item.name == "Nieznany"
    assert api.calls("members") == []


# --- topic -----------------------------------------------------------------------------------


async def test_topic_sorted_by_last_message_trimmed_with_total_from_all(make: Make) -> None:
    api = FakeChatApi()
    for i in range(25):
        space_id = f"S{i:02d}"
        at = ago(minutes=100 - (i // 2))  # pairs with the same time: tie broken by id
        api.add_space(
            space(space_id, at, name="N" * 300),
            last_read=iso(ago(days=1)),
            messages=[
                message(space_id, "M", at, sender_name="Ż" * 300, text="ź" * 50 + " x" * 200)
            ],
        )
    env = make(api, max_items=20)
    data = await env.source.poll()
    assert data.unread_total == 25
    assert len(data.spaces) == 20
    expected = sorted(
        (f"S{i:02d}" for i in range(25)), key=lambda space_id: (-(int(space_id[1:]) // 2), space_id)
    )
    assert [item.id for item in data.spaces] == expected[:20]
    for item in data.spaces:
        assert len(item.name) <= 140
        assert item.last is not None
        assert len(item.last.text) <= 140
        assert len(item.last.sender) <= 140


async def test_twenty_spaces_with_full_previews_fit_in_16_kb(make: Make) -> None:
    api = FakeChatApi()
    for i in range(20):
        space_id = f"AAAAspace{i:02d}x"
        api.add_space(
            space(space_id, ago(minutes=i + 1), name="N" * 200),
            last_read=iso(ago(days=1)),
            messages=[
                message(
                    space_id,
                    f"M{i}" * 10,
                    ago(minutes=i + 1),
                    sender_name="S" * 200,
                    text="T" * 400,
                )
            ],
        )
    env = make(api)
    data = await env.source.poll()
    assert len(data.spaces) == 20
    assert len(data.model_dump_json().encode()) <= 16 * 1024


# --- muted spaces ------------------------------------------------------------------------------


def test_muted_constant() -> None:
    assert MUTED == "MUTED"


async def test_muted_space_is_like_without_unread(make: Make) -> None:
    api = three_space_api()
    api.notification_settings["B"] = {"muteSetting": "MUTED"}
    env = make(api)
    data = await env.source.poll()
    assert set(by_id(data)) == {"A", "C"}
    assert data.unread_total == 2
    assert api.calls("messages", "B") == []
    assert api.calls("members", "B") == []
    assert len(api.calls("notification", "B")) == 1
    assert len(api.calls("readstate", "B")) == 1
    # The second read with a new message in the muted B does not announce it.
    api.set_active("B", ago(minutes=1))
    api.messages["B"].append(message("B", "NEW", ago(minutes=1)))
    await env.source.poll()
    assert await env.delivered() == []


@pytest.mark.parametrize(
    "setting",
    [
        {"muteSetting": "UNMUTED"},
        {},
        {"muteSetting": "SOMETHING_NEW"},
        {"muteSetting": 1},
        {"muteSetting": None},
    ],
)
async def test_not_muted_space_is_reported_as_before(make: Make, setting: dict[str, Any]) -> None:
    api = three_space_api()
    api.notification_settings["B"] = setting
    env = make(api)
    await env.source.poll()  # fills the memory (`new_item` seeding)
    api.set_active("B", ago(minutes=1))
    api.messages["B"].append(message("B", "NEW", ago(minutes=1)))
    data = await env.source.poll()
    assert set(by_id(data)) == {"A", "B", "C"}
    assert by_id(data)["B"].unread == 2
    assert data.unread_total == 4
    assert await env.delivered() == [
        {"topic": "chat", "id": "spaces/B/messages/NEW", "title": "Przestrzeń B"}
    ]
    assert len(api.calls("messages", "B")) == 2


async def test_notification_setting_404_means_not_muted(make: Make) -> None:
    api = three_space_api()
    api.errors[("notification", "B")] = 404
    env = make(api)
    data = await env.source.poll()
    assert set(by_id(data)) == {"A", "B", "C"}
    assert data.unread_total == 3
    assert len(api.calls("messages", "B")) == 1


async def test_notification_setting_server_error_fails_poll(make: Make) -> None:
    api = three_space_api()
    api.errors[("notification", "B")] = 500
    env = make(api)
    with pytest.raises(SourceFailure) as info:
        await env.source.poll()
    assert info.value.kind is ErrorKind.NETWORK
    assert SECRET not in info.value.message


async def test_space_read_up_to_last_active_skips_notification_setting(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(space("R", ago(hours=5), name="R"), last_read=iso(ago(hours=5)))
    api.add_space(
        space("U", ago(hours=2), name="U"),
        last_read=iso(ago(hours=1)),
        messages=[message("U", "MU", ago(hours=2))],
    )
    env = make(api)
    await env.source.poll()
    assert api.calls("notification") == []
    assert len(api.calls("readstate")) == 2


async def test_space_muted_after_it_appeared_disappears_on_next_poll(make: Make) -> None:
    api = three_space_api()
    env = make(api)
    first = await env.source.poll()
    assert set(by_id(first)) == {"A", "B", "C"}
    assert first.unread_total == 3
    api.notification_settings["B"] = {"muteSetting": "MUTED"}
    second = await env.source.poll()
    assert set(by_id(second)) == {"A", "C"}
    assert second.unread_total == 2


async def test_muted_space_is_not_rechecked_until_last_active_changes(make: Make) -> None:
    api = three_space_api()
    api.notification_settings["B"] = {"muteSetting": "MUTED"}
    env = make(api)
    await env.source.poll()
    api.requests.clear()
    await env.source.poll()
    assert api.calls("readstate", "B") == []
    assert api.calls("notification", "B") == []
    api.set_active("B", ago(minutes=1))
    api.messages["B"].append(message("B", "NEW", ago(minutes=1)))
    data = await env.source.poll()
    assert len(api.calls("readstate", "B")) == 1
    assert len(api.calls("notification", "B")) == 1
    assert api.calls("messages", "B") == []
    assert set(by_id(data)) == {"A", "C"}


async def test_unmuted_after_last_active_change_is_reported(make: Make) -> None:
    api = three_space_api()
    api.notification_settings["B"] = {"muteSetting": "MUTED"}
    env = make(api)
    await env.source.poll()
    api.notification_settings["B"] = {"muteSetting": "UNMUTED"}
    api.set_active("B", ago(minutes=1))
    api.messages["B"].append(message("B", "NEW", ago(minutes=1)))
    data = await env.source.poll()
    assert by_id(data)["B"].unread == 2


async def test_token_with_four_old_scopes_is_auth_error_with_fix(tmp_path: Path) -> None:
    path = tmp_path / "google" / "token-work.json"
    old_scopes = [s for s in SCOPES_CHAT if not s.endswith("spacesettings")]
    assert len(old_scopes) == 4
    write_token_file(path, token_info(scopes=sorted([*SCOPES_IDENTITY, *old_scopes]), sub=ME_SUB))
    account = GoogleAccount("work", "a@example.com", path, **MASKING, refresh=FakeRefresh())
    clock = FakeClock(NOW)
    async with httpx.AsyncClient() as http:
        source = ChatSource(
            ChatClient(http, account),
            ChatConfig(),
            clock,
            seen=SeenStore(Database(None)),
            events=EventBus(clock),
            max_items=20,
        )
        with pytest.raises(SourceFailure) as info:
            await source.poll()
    assert info.value.kind is ErrorKind.AUTH
    assert info.value.message == (
        "Google (work): token bez wymaganych uprawnień, uruchom zerknij auth google --account work"
    )


# --- errors ----------------------------------------------------------------------------------


@pytest.mark.parametrize(("kind", "status"), [("readstate", 404), ("messages", 403)])
async def test_single_space_403_or_404_is_skipped_and_retried(
    make: Make, kind: str, status: int
) -> None:
    api = three_space_api()
    api.errors[(kind, "B")] = status
    env = make(api)
    data = await env.source.poll()
    assert set(by_id(data)) == {"A", "C"}
    assert data.unread_total == 2
    api.requests.clear()
    del api.errors[(kind, "B")]
    second = await env.source.poll()
    assert len(api.calls("readstate", "B")) == 1
    assert set(by_id(second)) == {"A", "B", "C"}


async def test_space_failure_keeps_remembered_values(make: Make) -> None:
    api = three_space_api()
    env = make(api)
    first = await env.source.poll()
    api.errors[("readstate", "B")] = 404
    second = await env.source.poll()
    assert by_id(second)["B"] == by_id(first)["B"]
    assert second.unread_total == 3


async def test_skipped_read_space_keeps_old_last_active_so_change_is_rechecked(
    make: Make,
) -> None:
    api = FakeChatApi()
    api.add_space(space("R", ago(hours=5), name="R"), last_read=iso(ago(hours=5)))
    env = make(api)
    await env.source.poll()
    api.set_active("R", ago(minutes=1))
    api.messages["R"] = [message("R", "M", ago(minutes=1))]
    api.errors[("readstate", "R")] = 404
    assert (await env.source.poll()).spaces == []
    del api.errors[("readstate", "R")]
    api.requests.clear()
    data = await env.source.poll()
    assert len(api.calls("readstate", "R")) == 1
    assert [item.id for item in data.spaces] == ["R"]


async def test_server_error_in_one_space_fails_whole_poll_and_keeps_memory(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(space("R", ago(hours=5), name="R"), last_read=iso(ago(hours=5)))
    api.add_space(space("S", ago(hours=6), name="S"), last_read=iso(ago(hours=6)))
    env = make(api)
    await env.source.poll()
    api.set_active("R", ago(minutes=1))
    api.set_active("S", ago(minutes=2))
    api.messages["R"] = [message("R", "M1", ago(minutes=1))]
    api.messages["S"] = [message("S", "M2", ago(minutes=2))]
    api.errors[("messages", "S")] = 500
    with pytest.raises(SourceFailure) as info:
        await env.source.poll()
    assert info.value.kind is ErrorKind.NETWORK
    assert SECRET not in info.value.message
    del api.errors[("messages", "S")]
    api.requests.clear()
    data = await env.source.poll()
    assert {space_id for kind, space_id in api.space_calls() if kind == "readstate"} == {
        "R",
        "S",
    }
    assert set(by_id(data)) == {"R", "S"}


async def test_failed_first_poll_keeps_first_poll_selection(make: Make) -> None:
    api = first_poll_api()
    api.errors[("readstate", "A")] = 500
    env = make(api)
    with pytest.raises(SourceFailure):
        await env.source.poll()
    del api.errors[("readstate", "A")]
    api.requests.clear()
    await env.source.poll()
    assert api.calls("readstate", "OLD") == []
    assert len(api.calls("readstate", "A")) == 1


async def test_spaces_list_404_is_config_with_hint(make: Make) -> None:
    api = FakeChatApi()
    api.errors[("spaces", "")] = 404
    env = make(api)
    with pytest.raises(SourceFailure) as info:
        await env.source.poll()
    assert info.value.kind is ErrorKind.CONFIG
    assert info.value.message == (
        "Google Chat: HTTP 404 (brak konfiguracji Chat App w Google Cloud, zob. docs/setup.md)"
    )


async def test_unexpected_message_shape_is_internal_without_content(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(
        space("A", ago(minutes=1), name="A"),
        last_read=iso(ago(days=1)),
        messages=[message("A", "M", ago(minutes=1))],
    )
    env = make(api)
    await env.source.poll()
    api.set_active("A", ago(seconds=30))
    api.messages["A"].append({**message("A", "BAD", ago(seconds=30)), "sender": SECRET})
    with pytest.raises(SourceFailure) as info:
        await env.source.poll()
    assert info.value.kind is ErrorKind.INTERNAL
    assert info.value.message == "Google Chat: nieoczekiwany kształt odpowiedzi (str)"


async def test_unparseable_create_time_is_internal_without_content(make: Make) -> None:
    api = FakeChatApi()
    api.add_space(space("A", ago(minutes=1), name="A"), last_read=iso(ago(days=1)))
    env = make(api)
    bad = {**message("A", "M", ago(minutes=1)), "createTime": SECRET}
    # The fake filters by `createTime`, so we supply this message bypassing the filter.
    api.raw_messages["A"] = [bad]
    with pytest.raises(SourceFailure) as info:
        await env.source.poll()
    assert info.value.kind is ErrorKind.INTERNAL
    assert SECRET not in info.value.message


async def test_interval_is_config_interval(make: Make) -> None:
    env = make(FakeChatApi(), config=ChatConfig(interval_s=90))
    assert env.source.interval() == 90


# --- concurrency -----------------------------------------------------------------------------


async def test_at_most_eight_space_requests_in_flight(make: Make) -> None:
    api = FakeChatApi()
    for i in range(20):
        api.add_space(space(f"S{i:02d}", ago(minutes=i + 1), name="N"), last_read=iso(ago(days=1)))
    api.delay_s = 0.01
    env = make(api)
    await env.source.poll()
    assert len(api.calls("readstate")) == 20
    assert 1 < api.max_in_flight <= MAX_CONCURRENT == 8


# --- new_item --------------------------------------------------------------------------------


async def test_new_item_first_poll_only_seeds(make: Make) -> None:
    api = three_space_api()
    env = make(api)
    await env.source.poll()
    assert await env.delivered() == []


async def test_new_item_for_one_new_unread_message(make: Make) -> None:
    api = three_space_api()
    env = make(api)
    await env.source.poll()
    api.set_active("B", ago(minutes=1))
    api.messages["B"].append(message("B", "NEW", ago(minutes=1)))
    await env.source.poll()
    assert await env.delivered() == [
        {"topic": "chat", "id": "spaces/B/messages/NEW", "title": "Przestrzeń B"}
    ]


async def test_new_item_six_at_once_is_one_bulk_event(make: Make) -> None:
    api = three_space_api()
    env = make(api)
    await env.source.poll()
    api.set_active("A", ago(minutes=1))
    api.messages["A"] += [message("A", f"N{i}", ago(minutes=1 + i)) for i in range(6)]
    await env.source.poll()
    assert await env.delivered() == [{"topic": "chat", "count": 6}]


async def test_new_item_includes_remembered_and_trimmed_spaces(make: Make) -> None:
    api = three_space_api()
    env = make(api, max_items=1)
    await env.source.poll()
    api.add_space(
        space("Z", ago(days=3), name="Zaległa"),
        last_read=iso(ago(days=4)),
        messages=[message("Z", "OLDMSG", ago(days=3))],
    )
    data = await env.source.poll()
    assert [item.id for item in data.spaces] == ["A"]
    assert await env.delivered() == [
        {"topic": "chat", "id": "spaces/Z/messages/OLDMSG", "title": "Zaległa"}
    ]


async def test_new_item_seen_store_error_still_returns_data(make: Make) -> None:
    api = three_space_api()
    env = make(api, seen=BrokenSeen())
    data = await env.source.poll()
    assert data.unread_total == 3
    await env.source.poll()
    assert await env.delivered() == []


# --- privacy ---------------------------------------------------------------------------------


async def test_locked_projection_hides_content(make: Make) -> None:
    api = first_poll_api()
    env = make(api)
    data = await env.source.poll()
    state = TopicState(status=TopicStatus.OK, updated_at=NOW, data=data.model_dump(mode="json"))
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_topic(
        "chat", state, active=False
    )
    assert projected.status is TopicStatus.REDACTED
    assert projected.data == {"count": data.unread_total}
    dumped = json.dumps(projected.model_dump(mode="json"), ensure_ascii=False)
    for secret in ("Zespół", "Ola", "Pierwsza", "Nadawca", "chat.google.com", "spaces/"):
        assert secret not in dumped


async def test_locked_new_item_is_count_only(make: Make) -> None:
    api = three_space_api()
    env = make(api)
    events = env.bus.subscribe()
    await env.source.poll()
    api.set_active("B", ago(minutes=1))
    api.messages["B"].append(message("B", "NEW", ago(minutes=1)))
    await env.source.poll()
    event = await events.next()
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_event(
        event, active=False
    )
    assert projected.data == {"topic": "chat", "count": 1}
