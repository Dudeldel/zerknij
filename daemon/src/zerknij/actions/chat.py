"""`chat.open` action (spec §9): opens the Chat space at the address from the `chat` topic."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.store import StateStore
from zerknij.integrations.chrome import UrlOpener
from zerknij.integrations.launcher import LaunchError

NOT_FOUND = "chat.open: brak przestrzeni o tym id w temacie chat"


class ChatOpenParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=200)


def _space_url(store: StateStore, space_id: str) -> str:
    """Space URL from the topic data, also `stale`; the client does not give the address (spec
    §9).
    """
    state = store.get("chat")
    data = state.data if state is not None else None
    spaces = data.get("spaces") if data is not None else None
    if isinstance(spaces, list):
        for space in spaces:
            if isinstance(space, dict) and space.get("id") == space_id:
                url = space.get("url")
                if isinstance(url, str):
                    return url
    raise ActionError("not_found", NOT_FOUND)


def register_chat_actions(registry: ActionRegistry, store: StateStore, opener: UrlOpener) -> None:
    async def open_space(params: ChatOpenParams) -> dict[str, Any]:
        url = _space_url(store, params.id)
        try:
            await opener.open(url)
        except LaunchError as exc:
            raise ActionError("failed", f"chat.open: {exc}") from exc
        return {}

    registry.register("chat.open", ChatOpenParams, open_space)
