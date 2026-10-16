"""`mic.toggle_mute` and `mic.set_mute` actions (spec §9): muting the default microphone."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictBool

from zerknij.core.actions import ActionError, ActionRegistry, NoParams
from zerknij.modules.mic.source import MicSource
from zerknij.platform.microphone import MicrophoneError


class SetMuteParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    muted: StrictBool


def register_mic_actions(registry: ActionRegistry, source: MicSource) -> None:
    async def mute(value: bool | Literal["toggle"]) -> dict[str, bool]:
        try:
            return {"muted": await source.set_mute(value)}
        except MicrophoneError as exc:
            raise ActionError("unavailable" if exc.missing else "failed", exc.message) from exc

    async def toggle_mute(_params: NoParams) -> dict[str, bool]:
        return await mute("toggle")

    async def set_mute(params: SetMuteParams) -> dict[str, bool]:
        return await mute(params.muted)

    registry.register("mic.toggle_mute", NoParams, toggle_mute)
    registry.register("mic.set_mute", SetMuteParams, set_mute)
