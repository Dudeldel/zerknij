"""Akcje `media.*` (M7, zadanie 2)."""

from collections.abc import AsyncIterator

import pytest

from deskstation.actions.media import MEDIA_ACTIONS, register_media_actions
from deskstation.config import MediaConfig
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.core.clock import SystemClock
from deskstation.core.db import Database
from deskstation.core.events import EventBus
from deskstation.core.store import StateStore
from deskstation.core.supervisor import Supervisor
from deskstation.sources.media import MediaSource
from tests.helpers.fake_mpris import ExportPlayer, track_metadata
from tests.helpers.wait import wait_until


def available(store: StateStore) -> bool:
    state = store.get("media")
    return state is not None and state.data is not None and bool(state.data["available"])


def published(store: StateStore) -> bool:
    state = store.get("media")
    return state is not None and state.data is not None


@pytest.fixture
async def media(private_bus: str) -> AsyncIterator[tuple[MediaSource, StateStore, ActionRegistry]]:
    clock = SystemClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    source = MediaSource(MediaConfig(player="testplayer"), bus_address=private_bus)
    supervisor.add(source)
    registry = ActionRegistry()
    register_media_actions(registry, source)
    supervisor.start()
    yield source, store, registry
    await supervisor.stop()


def test_media_actions_map_to_mpris_members() -> None:
    assert MEDIA_ACTIONS == {
        "media.play_pause": "PlayPause",
        "media.next": "Next",
        "media.previous": "Previous",
    }


async def test_actions_call_the_player(
    media: tuple[MediaSource, StateStore, ActionRegistry], players: ExportPlayer
) -> None:
    _source, store, registry = media
    handle = await players(status="Playing", metadata=track_metadata())
    await wait_until(lambda: available(store))
    for name in ("media.play_pause", "media.next", "media.previous"):
        assert await registry.invoke(name, {}, active=True) == {}
    assert handle.player.calls == ["PlayPause", "Next", "Previous"]


async def test_without_player_action_is_unavailable(
    media: tuple[MediaSource, StateStore, ActionRegistry],
) -> None:
    _source, store, registry = media
    await wait_until(lambda: published(store))
    with pytest.raises(ActionError) as info:
        await registry.invoke("media.play_pause", {}, active=True)
    assert info.value.code == "unavailable"
    assert info.value.message == "Odtwarzacz testplayer nie działa"


async def test_player_error_gives_failed_without_player_text(
    media: tuple[MediaSource, StateStore, ActionRegistry], players: ExportPlayer
) -> None:
    _source, store, registry = media
    handle = await players(status="Playing", metadata=track_metadata())
    await wait_until(lambda: available(store))
    handle.player.fail_with = "org.example.Error.Busy"
    with pytest.raises(ActionError) as info:
        await registry.invoke("media.next", {}, active=True)
    assert info.value.code == "failed"
    assert info.value.message == "media: org.example.Error.Busy"
    assert "SEKRET" not in info.value.message


async def test_extra_param_is_invalid(
    media: tuple[MediaSource, StateStore, ActionRegistry],
) -> None:
    _source, _store, registry = media
    with pytest.raises(ActionError) as info:
        await registry.invoke("media.play_pause", {"x": 1}, active=True)
    assert info.value.code == "invalid_params"


async def test_locked_session_gives_locked(
    media: tuple[MediaSource, StateStore, ActionRegistry], players: ExportPlayer
) -> None:
    _source, store, registry = media
    handle = await players(status="Playing", metadata=track_metadata())
    await wait_until(lambda: available(store))
    with pytest.raises(ActionError) as info:
        await registry.invoke("media.play_pause", {}, active=False)
    assert info.value.code == "locked"
    assert handle.player.calls == []
