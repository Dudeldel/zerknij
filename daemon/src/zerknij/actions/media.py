"""`media.*` actions (spec §9): control of the MPRIS player from the config."""

from typing import Any

from zerknij.core.actions import ActionRegistry, NoParams
from zerknij.sources.media import MediaSource

MEDIA_ACTIONS: dict[str, str] = {
    "media.play_pause": "PlayPause",
    "media.next": "Next",
    "media.previous": "Previous",
}


def register_media_actions(registry: ActionRegistry, source: MediaSource) -> None:
    for name, member in MEDIA_ACTIONS.items():

        async def handler(_params: NoParams, member: str = member) -> dict[str, Any]:
            await source.command(member)
            return {}

        registry.register(name, NoParams, handler)
