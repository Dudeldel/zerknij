"""`messengers.open` action (spec §9): switches to the messenger's tab or opens it."""

from typing import Any

from pydantic import BaseModel, ConfigDict

from zerknij.config import MessengerApp
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.integrations.chrome import UrlOpener
from zerknij.integrations.launcher import LaunchError

# Messenger at facebook.com/messages (decision 19); the address is also `match` for `open_or_focus`.
MESSENGER_URLS: dict[MessengerApp, str] = {
    "messenger": "https://www.facebook.com/messages/",
    "whatsapp": "https://web.whatsapp.com/",
}


class OpenParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app: MessengerApp


def register_messengers_actions(registry: ActionRegistry, opener: UrlOpener) -> None:
    async def open_app(params: OpenParams) -> dict[str, Any]:
        url = MESSENGER_URLS[params.app]
        try:
            await opener.open(url, match=url)
        except LaunchError as exc:
            raise ActionError("failed", f"messengers.open: {exc}") from exc
        return {}

    registry.register("messengers.open", OpenParams, open_app)
