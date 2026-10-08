"""Akcja `source.refresh` (spec §9)."""

from typing import Any

from pydantic import BaseModel, ConfigDict

from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.core.supervisor import Supervisor


class RefreshParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: str


def register_refresh(registry: ActionRegistry, supervisor: Supervisor) -> None:
    async def refresh(params: RefreshParams) -> dict[str, Any]:
        if not supervisor.refresh(params.topic):
            raise ActionError("not_found", f"Nieznany temat: {params.topic}")
        return {}

    registry.register("source.refresh", RefreshParams, refresh)
