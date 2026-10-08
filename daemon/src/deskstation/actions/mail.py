"""Akcja `mail.open` (spec §9): otwiera wiadomość pod adresem webmaila z tematu `mail`.

Komunikaty błędów składają się wyłącznie ze stałych i `LaunchError` (stałe i nazwa programu);
nigdy nie powtarzają `id` od klienta ani treści poczty (spec §12).
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from deskstation.config import MailConfig
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.core.store import StateStore
from deskstation.integrations.chrome import UrlOpener
from deskstation.integrations.launcher import LaunchError
from deskstation.sources.mail import MAIL_ID_MAX_CHARS

NOT_FOUND = "mail.open: brak wiadomości o tym id w temacie mail"
NO_ACCOUNT = "mail.open: konto tej wiadomości nie ma wpisu w mail.accounts"


class MailOpenParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=MAIL_ID_MAX_CHARS)


def register_mail_actions(
    registry: ActionRegistry, *, store: StateStore, opener: UrlOpener, config: MailConfig
) -> None:
    def _message(message_id: str) -> dict[str, Any]:
        """Wpis o tym `id` w danych tematu `mail` (także `stale`); inaczej `not_found`."""
        state = store.get("mail")
        data = state.data if state is not None else None
        messages = data.get("messages") if data is not None else None
        if isinstance(messages, list):
            for message in messages:
                if isinstance(message, dict) and message.get("id") == message_id:
                    return message
        raise ActionError("not_found", NOT_FOUND)

    def _url_and_match(message: dict[str, Any]) -> tuple[str, str | None]:
        """Adres z tematu oraz `match` (decyzja 8): pełny link dla Gmaila, `None` dla reszty."""
        state = store.get("mail")
        data = state.data if state is not None else None
        accounts = data.get("accounts") if data is not None else None
        email = None
        if isinstance(accounts, list):
            for account in accounts:
                if isinstance(account, dict) and account.get("id") == message.get("account_id"):
                    email = account.get("email")
                    break
        account_cfg = config.account_for(email) if isinstance(email, str) else None
        if account_cfg is None:
            raise ActionError("not_found", NO_ACCOUNT)
        url = message.get("url")
        if not isinstance(url, str):
            raise ActionError("not_found", NOT_FOUND)
        match = url if account_cfg.webmail == "gmail" else None
        return url, match

    async def open_mail(params: MailOpenParams) -> dict[str, Any]:
        message = _message(params.id)
        url, match = _url_and_match(message)
        try:
            await opener.open(url, match=match)
        except LaunchError as exc:
            raise ActionError("failed", f"mail.open: {exc}") from exc
        return {}

    registry.register("mail.open", MailOpenParams, open_mail)
