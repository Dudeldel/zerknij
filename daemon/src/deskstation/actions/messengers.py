"""Akcja `messengers.open` (spec §9): przełącza na kartę komunikatora albo ją otwiera."""

from typing import Any

from pydantic import BaseModel, ConfigDict

from deskstation.config import MessengerApp
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.integrations.chrome import UrlOpener
from deskstation.integrations.launcher import LaunchError

# Messenger na facebook.com/messages (decyzja 19); adres jest też `match` dla `open_or_focus`.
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
