"""Akcja `chat.open` (spec §9): URL przestrzeni wyłącznie z tematu `chat`."""

from typing import Any

import pytest

from deskstation.actions.chat import ChatOpenParams, register_chat_actions
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.core.db import Database
from deskstation.core.store import StateStore
from deskstation.core.topics import ErrorKind
from deskstation.integrations.launcher import LaunchError
from deskstation.sources.chat import ChatData, ChatLast, ChatSpace
from tests.helpers.clock import DEFAULT_START, FakeClock
from tests.helpers.opener import RecordingOpener

NOT_FOUND = "chat.open: brak przestrzeni o tym id w temacie chat"


def chat_data() -> ChatData:
    last = ChatLast(sender="Ola", text="Cześć", at=DEFAULT_START)
    return ChatData(
        unread_total=3,
        spaces=[
            ChatSpace(
                id="AAAA1",
                name="Zespół",
                kind="space",
                unread=2,
                last=last,
                url="https://chat.google.com/room/AAAA1",
            ),
            ChatSpace(
                id="DM1",
                name="Ola",
                kind="dm",
                unread=1,
                last=last,
                url="https://chat.google.com/dm/DM1",
            ),
        ],
    )


def make_env(*, publish: bool = True) -> tuple[ActionRegistry, StateStore, RecordingOpener]:
    store = StateStore(Database(None), FakeClock())
    store.register("chat")
    if publish:
        store.publish("chat", chat_data())
    registry = ActionRegistry()
    opener = RecordingOpener()
    register_chat_actions(registry, store, opener)
    return registry, store, opener


async def error_of(
    registry: ActionRegistry, params: dict[str, Any], *, active: bool = True
) -> ActionError:
    with pytest.raises(ActionError) as info:
        await registry.invoke("chat.open", params, active=active)
    return info.value


async def test_registers_chat_open() -> None:
    registry, *_ = make_env()
    assert "chat.open" in registry.names()


async def test_opens_exact_url_of_known_space() -> None:
    registry, _, opener = make_env()
    assert await registry.invoke("chat.open", {"id": "DM1"}, active=True) == {}
    assert opener.urls == ["https://chat.google.com/dm/DM1"]


async def test_unknown_id_is_not_found_without_open() -> None:
    registry, _, opener = make_env()
    error = await error_of(registry, {"id": "NIEMA"})
    assert error.code == "not_found"
    assert error.message == NOT_FOUND
    assert opener.urls == []


async def test_topic_without_data_is_not_found() -> None:
    registry, _, opener = make_env(publish=False)
    error = await error_of(registry, {"id": "DM1"})
    assert error.code == "not_found"
    assert opener.urls == []


async def test_missing_topic_is_not_found() -> None:
    store = StateStore(Database(None), FakeClock())
    registry = ActionRegistry()
    opener = RecordingOpener()
    register_chat_actions(registry, store, opener)
    assert (await error_of(registry, {"id": "DM1"})).code == "not_found"


async def test_stale_topic_with_data_still_works() -> None:
    registry, store, opener = make_env()
    store.fail("chat", ErrorKind.NETWORK, "Google Chat: HTTP 500")
    state = store.get("chat")
    assert state is not None and state.status == "stale"
    assert await registry.invoke("chat.open", {"id": "AAAA1"}, active=True) == {}
    assert opener.urls == ["https://chat.google.com/room/AAAA1"]


async def test_launch_error_is_failed() -> None:
    registry, _, opener = make_env()
    opener.error = LaunchError("Nie udało się wywołać systemd-run dla chrome")
    error = await error_of(registry, {"id": "DM1"})
    assert error.code == "failed"
    assert error.message == "chat.open: Nie udało się wywołać systemd-run dla chrome"


async def test_locked_is_refused_without_open() -> None:
    registry, _, opener = make_env()
    assert (await error_of(registry, {"id": "DM1"}, active=False)).code == "locked"
    assert opener.urls == []


@pytest.mark.parametrize(
    "params", [{"id": "DM1", "url": "https://evil.example"}, {}, {"id": ""}, {"id": "x" * 201}]
)
async def test_invalid_params(params: dict[str, Any]) -> None:
    registry, _, opener = make_env()
    assert (await error_of(registry, params)).code == "invalid_params"
    assert opener.urls == []


def test_params_model_limits() -> None:
    assert ChatOpenParams(id="x" * 200).id == "x" * 200
