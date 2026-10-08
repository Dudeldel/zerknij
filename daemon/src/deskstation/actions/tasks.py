"""Akcje `tasks.complete` i `tasks.uncomplete` (spec §9)."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from deskstation.core.actions import ActionRegistry
from deskstation.core.supervisor import Supervisor
from deskstation.sources.tasks import TasksSource


class TaskIdParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # `<lista>/<zadanie>`, każda część do 200 znaków; postać sprawdza źródło.
    id: str = Field(min_length=3, max_length=401)


def register_tasks_actions(
    registry: ActionRegistry, source: TasksSource, supervisor: Supervisor
) -> None:
    async def complete(params: TaskIdParams) -> dict[str, Any]:
        await source.complete(params.id)
        supervisor.refresh(source.topic)
        return {}

    async def uncomplete(params: TaskIdParams) -> dict[str, Any]:
        await source.uncomplete(params.id)
        supervisor.refresh(source.topic)
        return {}

    registry.register("tasks.complete", TaskIdParams, complete)
    registry.register("tasks.uncomplete", TaskIdParams, uncomplete)
