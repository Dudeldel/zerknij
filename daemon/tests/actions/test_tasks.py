"""Akcje `tasks.complete` i `tasks.uncomplete` (spec §9) przez rejestr akcji."""

from typing import Any

import pytest

from deskstation.actions.tasks import TaskIdParams, register_tasks_actions
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.sources.tasks import TasksSource
from tests.helpers.tasks import FakeClient, Published, make_source, simple_client


class FakeSupervisor:
    def __init__(self) -> None:
        self.refreshed: list[str] = []

    def refresh(self, topic: str) -> bool:
        self.refreshed.append(topic)
        return True


async def make_env() -> tuple[ActionRegistry, FakeClient, Published, FakeSupervisor, TasksSource]:
    client = simple_client()
    source, published = make_source(client)
    await source.poll()
    registry = ActionRegistry()
    supervisor = FakeSupervisor()
    register_tasks_actions(registry, source, supervisor)  # type: ignore[arg-type]
    return registry, client, published, supervisor, source


async def code_of(
    registry: ActionRegistry, name: str, params: dict[str, Any], *, active: bool = True
) -> str:
    with pytest.raises(ActionError) as info:
        await registry.invoke(name, params, active=active)
    return info.value.code


async def test_registers_both_actions() -> None:
    registry, *_ = await make_env()
    assert {"tasks.complete", "tasks.uncomplete"} <= set(registry.names())


async def test_complete_success_refreshes_topic() -> None:
    registry, client, published, supervisor, _ = await make_env()
    assert await registry.invoke("tasks.complete", {"id": "L1/a"}, active=True) == {}
    assert client.patches == [("L1", "a", {"status": "completed"})]
    assert published.last_ids == ["L1/b", "L2/c"]
    assert supervisor.refreshed == ["tasks"]


async def test_uncomplete_success_refreshes_topic() -> None:
    registry, client, _, supervisor, _ = await make_env()
    assert await registry.invoke("tasks.uncomplete", {"id": "L2/x"}, active=True) == {}
    assert client.patches == [("L2", "x", {"status": "needsAction", "completed": None})]
    assert supervisor.refreshed == ["tasks"]


async def test_failure_does_not_refresh() -> None:
    registry, client, _, supervisor, _ = await make_env()
    client.patch_status = 500
    assert await code_of(registry, "tasks.complete", {"id": "L1/a"}) == "failed"
    assert await code_of(registry, "tasks.uncomplete", {"id": "L1/a"}) == "failed"
    assert supervisor.refreshed == []


@pytest.mark.parametrize("name", ["tasks.complete", "tasks.uncomplete"])
async def test_locked_without_request(name: str) -> None:
    registry, client, published, supervisor, _ = await make_env()
    assert await code_of(registry, name, {"id": "L1/a"}, active=False) == "locked"
    assert client.patches == []
    assert published.items == []
    assert supervisor.refreshed == []


@pytest.mark.parametrize("name", ["tasks.complete", "tasks.uncomplete"])
@pytest.mark.parametrize(
    "params",
    [{}, {"id": "L1/a", "extra": 1}, {"id": "ab"}, {"id": "a" * 402}, {"id": 5}],
)
async def test_invalid_params_without_request(name: str, params: dict[str, Any]) -> None:
    registry, client, _, _, _ = await make_env()
    assert await code_of(registry, name, params) == "invalid_params"
    assert client.patches == []


@pytest.mark.parametrize("name", ["tasks.complete", "tasks.uncomplete"])
async def test_bad_id_shape_is_invalid_params(name: str) -> None:
    registry, client, _, _, _ = await make_env()
    assert await code_of(registry, name, {"id": "../x/y"}) == "invalid_params"
    assert client.patches == []


def test_params_bounds() -> None:
    assert TaskIdParams(id="a/b").id == "a/b"
    assert TaskIdParams(id="a" * 200 + "/" + "b" * 200).id
