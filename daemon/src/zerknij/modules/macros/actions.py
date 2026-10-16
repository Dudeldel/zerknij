"""`macro.run` action (spec §9, §10.1)."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from zerknij.core.actions import ActionRegistry
from zerknij.modules.macros.config import MACRO_ID_MAX, MACRO_ID_PATTERN
from zerknij.modules.macros.engine import MacroEngine

# A macro has its own step limits; the registry's default 30 s would cut off e.g. Startup.
MACRO_ACTION_TIMEOUT_S = 600.0


class MacroRunParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=MACRO_ID_PATTERN, max_length=MACRO_ID_MAX)


def register_macro_actions(registry: ActionRegistry, engine: MacroEngine) -> None:
    async def run(params: MacroRunParams) -> dict[str, Any]:
        return await engine.run(params.id)

    registry.register("macro.run", MacroRunParams, run, timeout_s=MACRO_ACTION_TIMEOUT_S)
