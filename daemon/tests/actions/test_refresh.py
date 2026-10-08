"""Akcja `source.refresh` (spec §9): wybudza źródło najwyżej raz na 5 s."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest

from deskstation.actions.refresh import register_refresh
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.core.db import Database
from deskstation.core.events import EventBus
from deskstation.core.store import StateStore
from deskstation.core.supervisor import REFRESH_MIN_INTERVAL_S, Supervisor
from tests.helpers.clock import FakeClock
from tests.helpers.sources import ScriptedSource, Value
from tests.helpers.wait import wait_until

Env = tuple[ActionRegistry, ScriptedSource, FakeClock]


@pytest.fixture
async def env() -> AsyncIterator[Env]:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    source = ScriptedSource("weather", [Value(n=1)], interval=3600)
    supervisor.add(source)
    registry = ActionRegistry()
    register_refresh(registry, supervisor)
    supervisor.start()
    await wait_until(lambda: source.calls == 1)
    yield registry, source, clock
    await supervisor.stop()


async def refresh(
    registry: ActionRegistry, params: dict[str, Any], *, active: bool = True
) -> dict[str, Any]:
    return await registry.invoke("source.refresh", params, active=active)


async def code_of(registry: ActionRegistry, params: dict[str, Any], *, active: bool = True) -> str:
    with pytest.raises(ActionError) as excinfo:
        await refresh(registry, params, active=active)
    return excinfo.value.code


async def test_refresh_wakes_source_at_most_every_5_s(env: Env) -> None:
    registry, source, clock = env
    assert await refresh(registry, {"topic": "weather"}) == {}
    await wait_until(lambda: source.calls == 2)
    assert await refresh(registry, {"topic": "weather"}) == {}  # w ciągu 5 s: bez błędu
    await asyncio.sleep(0.05)
    assert source.calls == 2
    clock.advance(REFRESH_MIN_INTERVAL_S)
    assert await refresh(registry, {"topic": "weather"}) == {}
    await wait_until(lambda: source.calls == 3)


async def test_unknown_topic_is_not_found(env: Env) -> None:
    registry, _, _ = env
    assert await code_of(registry, {"topic": "nie_ma"}) == "not_found"


async def test_locked_refresh_is_rejected_without_waking(env: Env) -> None:
    registry, source, _ = env
    assert await code_of(registry, {"topic": "weather"}, active=False) == "locked"
    await asyncio.sleep(0.05)
    assert source.calls == 1


async def test_params_are_strict(env: Env) -> None:
    registry, _, _ = env
    assert await code_of(registry, {}) == "invalid_params"
    assert await code_of(registry, {"topic": "weather", "extra": 1}) == "invalid_params"
