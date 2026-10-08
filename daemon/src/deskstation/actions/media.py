"""Akcje `media.*` (spec §9): sterowanie odtwarzaczem MPRIS z configu."""

from typing import Any

from deskstation.core.actions import ActionRegistry, NoParams
from deskstation.sources.media import MediaSource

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
