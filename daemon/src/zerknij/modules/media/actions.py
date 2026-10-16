"""`media.*` actions (spec §9): control of the player from the config."""

from typing import Any

from zerknij.core.actions import ActionRegistry, NoParams
from zerknij.modules.media.source import MediaSource
from zerknij.platform.media import MediaCommand

MEDIA_ACTIONS: dict[str, MediaCommand] = {
    "media.play_pause": "PlayPause",
    "media.next": "Next",
    "media.previous": "Previous",
}


def register_media_actions(registry: ActionRegistry, source: MediaSource) -> None:
    for name, command in MEDIA_ACTIONS.items():

        async def handler(_params: NoParams, command: MediaCommand = command) -> dict[str, Any]:
            await source.command(command)
            return {}

        registry.register(name, NoParams, handler)
