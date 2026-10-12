"""`tasks.complete` and `tasks.uncomplete` actions (spec §9)."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from zerknij.core.actions import ActionRegistry
from zerknij.core.supervisor import Supervisor
from zerknij.sources.tasks import TasksSource


class TaskIdParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # `<list>/<task>`, each part up to 200 characters; the shape is checked by the source.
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
