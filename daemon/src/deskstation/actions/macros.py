"""Akcja `macro.run` (spec §9, §10.1)."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from deskstation.config import MACRO_ID_MAX, MACRO_ID_PATTERN
from deskstation.core.actions import ActionRegistry
from deskstation.macros.engine import MacroEngine

# Makro ma własne limity kroków; domyślne 30 s rejestru ucięłoby np. Startup.
MACRO_ACTION_TIMEOUT_S = 600.0


class MacroRunParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=MACRO_ID_PATTERN, max_length=MACRO_ID_MAX)


def register_macro_actions(registry: ActionRegistry, engine: MacroEngine) -> None:
    async def run(params: MacroRunParams) -> dict[str, Any]:
        return await engine.run(params.id)

    registry.register("macro.run", MacroRunParams, run, timeout_s=MACRO_ACTION_TIMEOUT_S)
