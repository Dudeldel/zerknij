"""Pomocniki testów M5: syntetyczny config, konta Thunderbirda i `mail_state`, serwer huba."""

from collections.abc import Awaitable, Callable
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestClient

from deskstation.api.auth import auth_middleware
from deskstation.config import MailAccountConfig, MailConfig, WebmailUrlConfig
from deskstation.hubs.base import ExtensionHub

AiohttpClient = Callable[[web.Application], Awaitable[TestClient[Any, Any]]]

TOKEN = "t" * 40

WORK_EMAIL = "praca@example.invalid"
PRIVATE_EMAIL = "prywatny@example.invalid"
O2_EMAIL = "o2@example.invalid"
OUTLOOK_EMAIL = "outlook@example.invalid"
OTHER_EMAIL = "inne@example.invalid"

O2_URL = "https://poczta.o2.pl/"
OUTLOOK_URL = "https://outlook.live.com/mail/0/"


def mail_config(*accounts: MailAccountConfig) -> MailConfig:
    """Config kont; bez argumentów cztery konta z adresami i etykietami testowymi."""
    if accounts:
        return MailConfig(accounts=list(accounts))
    return MailConfig(
        accounts=[
            MailAccountConfig(email=WORK_EMAIL, label="Praca", webmail="gmail"),
            MailAccountConfig(email=PRIVATE_EMAIL, label="Prywatny", webmail="gmail"),
            MailAccountConfig(email=O2_EMAIL, label="o2", webmail=WebmailUrlConfig(url=O2_URL)),
            MailAccountConfig(
                email=OUTLOOK_EMAIL, label="Outlook", webmail=WebmailUrlConfig(url=OUTLOOK_URL)
            ),
        ]
    )


def tb_account(id: str, email: str, *, name: str | None = None) -> dict[str, Any]:
    return {"id": id, "name": name if name is not None else "Konto testowe", "email": email}


def tb_message(
    account_id: str,
    message_id: str,
    *,
    date: str = "2026-10-02T08:15:00.000Z",
    tb_id: int = 1,
    sender: str = "Nadawca Testowy <nadawca@example.invalid>",
    subject: str = "Temat testowy",
) -> dict[str, Any]:
    return {
        "tb_id": tb_id,
        "message_id": message_id,
        "account_id": account_id,
        "from": sender,
        "subject": subject,
        "date": date,
    }


def mail_state(
    *,
    accounts: list[dict[str, Any]] | None = None,
    unread_counts: dict[str, int] | None = None,
    messages: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """`mail_state` z czterema kontami configu, licznikami 0 i bez wiadomości (domyślnie)."""
    if accounts is None:
        accounts = [
            tb_account("account1", WORK_EMAIL),
            tb_account("account2", PRIVATE_EMAIL),
            tb_account("account3", O2_EMAIL),
            tb_account("account4", OUTLOOK_EMAIL),
        ]
    if unread_counts is None:
        unread_counts = {"account1": 0, "account2": 0, "account3": 0, "account4": 0}
    if messages is None:
        messages = []
    return {"accounts": accounts, "unread_counts": unread_counts, "messages": messages}


async def serve_hub(aiohttp_client: AiohttpClient, hub: ExtensionHub) -> TestClient[Any, Any]:
    app = web.Application(middlewares=[auth_middleware(TOKEN)])
    app.add_routes(hub.routes())
    return await aiohttp_client(app)
