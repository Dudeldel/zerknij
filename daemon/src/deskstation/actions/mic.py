"""Akcje `mic.toggle_mute` i `mic.set_mute` (spec §9): wyciszenie domyślnego mikrofonu."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictBool

from deskstation.core.actions import ActionError, ActionRegistry, NoParams
from deskstation.integrations.pactl import PactlError
from deskstation.sources.mic import MicSource


class SetMuteParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    muted: StrictBool


def register_mic_actions(registry: ActionRegistry, source: MicSource) -> None:
    async def mute(value: bool | Literal["toggle"]) -> dict[str, bool]:
        try:
            return {"muted": await source.set_mute(value)}
        except PactlError as exc:
            raise ActionError("unavailable" if exc.missing else "failed", exc.message) from exc

    async def toggle_mute(_params: NoParams) -> dict[str, bool]:
        return await mute("toggle")

    async def set_mute(params: SetMuteParams) -> dict[str, bool]:
        return await mute(params.muted)

    registry.register("mic.toggle_mute", NoParams, toggle_mute)
    registry.register("mic.set_mute", SetMuteParams, set_mute)
