"""The `example.open` action: change the action name, its parameters and what it does here.

The URL comes only from the topic data, never from the client. Error messages are constants (and
`LaunchError`, itself built from constants): they never repeat the client's `id` or topic content.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from zerknij.contracts.browser import UrlOpener
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.store import StateStore
from zerknij.modules._template.source import TOPIC
from zerknij.platform.launcher import LaunchError

OPEN_ACTION = "example.open"
NOT_FOUND = "example.open: brak elementu o tym id w temacie example"


class OpenParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)


def register_example_actions(
    registry: ActionRegistry, *, store: StateStore, opener: UrlOpener
) -> None:
    def item_url(item_id: str) -> str:
        """URL of the item from the topic (also `stale`); `not_found` when it is not there."""
        state = store.get(TOPIC)
        data = state.data if state is not None else None
        items = data.get("items") if data is not None else None
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("id") == item_id:
                    url = item.get("url")
                    if isinstance(url, str):
                        return url
        raise ActionError("not_found", NOT_FOUND)

    async def open_item(params: OpenParams) -> dict[str, Any]:
        url = item_url(params.id)
        try:
            await opener.open(url)
        except LaunchError as exc:
            raise ActionError("failed", f"{OPEN_ACTION}: {exc}") from exc
        return {}

    registry.register(OPEN_ACTION, OpenParams, open_item)
