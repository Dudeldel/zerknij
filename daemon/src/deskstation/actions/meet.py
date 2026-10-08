"""Akcja `meet.join` (spec §9): dołącza do spotkania Meet z tematu `calendar`.

Adres do dołączenia ma `authuser` konta `work`, a przy połączonym rozszerzeniu idzie przez
`BrowserHub.meet_join` (auto-dołączanie). Bez rozszerzenia otwiera adres w Chrome.
"""

from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from pydantic import BaseModel, ConfigDict, Field

from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.core.store import StateStore
from deskstation.hubs.base import ExtensionError, to_action_error
from deskstation.hubs.browser import BrowserHub
from deskstation.integrations.chrome import UrlOpener
from deskstation.integrations.launcher import LaunchError

MEET_HOST = "meet.google.com"
NOT_FOUND = "meet.join: brak spotkania o tym id w temacie calendar"


class JoinParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1, max_length=1024)


def meet_join_url(meet_url: str, email: str) -> str | None:
    """Adres Meet z `authuser=<email>` zamiast dotychczasowego, bez fragmentu; `None` spoza Meet."""
    parts = urlsplit(meet_url)
    if parts.scheme != "https" or (parts.hostname or "").lower() != MEET_HOST:
        return None
    pairs = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key != "authuser"
    ]
    pairs.append(("authuser", email))
    query = urlencode(pairs, quote_via=quote, safe="@")
    return f"https://{MEET_HOST}{parts.path}?{query}"


def _meet_url_for(store: StateStore, event_id: str) -> str:
    """`meet_url` spotkania o danym `id` z tematu `calendar` (także `stale`)."""
    state = store.get("calendar")
    data = state.data if state is not None else None
    events = data.get("events") if isinstance(data, dict) else None
    if isinstance(events, list):
        for event in events:
            if isinstance(event, dict) and event.get("id") == event_id:
                meet_url = event.get("meet_url")
                if isinstance(meet_url, str):
                    return meet_url
    raise ActionError("not_found", NOT_FOUND)


def register_meet_actions(
    registry: ActionRegistry,
    *,
    store: StateStore,
    hub: BrowserHub,
    opener: UrlOpener,
    email: str,
) -> None:
    async def open_fallback(url: str) -> None:
        try:
            await opener.open(url)
        except LaunchError as exc:
            raise ActionError("failed", f"meet.join: {exc}") from exc

    async def join(params: JoinParams) -> dict[str, Any]:
        meet_url = _meet_url_for(store, params.event_id)
        target = meet_join_url(meet_url, email)
        if target is None:
            # Link spoza Meet (decyzja 7): otwórz surowy adres, bez auto-dołączania.
            await open_fallback(meet_url)
            return {"autojoin": False}
        if hub.connected:
            try:
                autojoin = await hub.meet_join(target, event_id=params.event_id)
            except ExtensionError as exc:
                raise to_action_error(exc) from exc
            return {"autojoin": autojoin}
        # Awaryjnie przez Chrome, bez znacznika #deskstation-autojoin.
        await open_fallback(target)
        return {"autojoin": False}

    registry.register("meet.join", JoinParams, join)
