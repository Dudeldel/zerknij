"""`mail` topic (spec §5.4, §7.6): mail state from `MailHub`, webmail links and `new_item`.

The event source waits for Thunderbird hub changes, builds the topic from accounts matched by
address to `mail.accounts` and announces new messages through `SeenStore`. Mail content
(subject, sender, address, Message-ID) does not reach the logs (spec §12); the hub and
`announce_new_items` already ensure that.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from zerknij.core.clock import TZ
from zerknij.core.events import EventBus
from zerknij.core.new_items import announce_new_items
from zerknij.core.preview import preview
from zerknij.core.seen import SeenStore
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.core.topics import ErrorKind
from zerknij.modules.mail.config import MailAccountConfig, MailConfig
from zerknij.modules.mail.hub import MAX_STATE_MESSAGES, MailHub, MailState

TOPIC = "mail"
NOT_CONNECTED = "Thunderbird niepołączony"
GMAIL_BASE = "https://mail.google.com/mail/u/"
MAIL_ID_MAX_CHARS = 1063  # 64 (account_id) + 1 ("/") + 998 (message_id)


class MailAccount(BaseModel):
    id: str
    label: str
    email: str
    unread: int


class MailMessage(BaseModel):
    # `from` is a Python keyword: `sender` in the model, `from` in JSON (topic and schema).
    model_config = ConfigDict(
        serialize_by_alias=True, validate_by_name=True, validate_by_alias=True
    )

    id: str
    account_id: str
    sender: str = Field(validation_alias="from", serialization_alias="from")
    subject: str
    received_at: datetime
    url: str


class MailData(BaseModel):
    unread_total: int
    accounts: list[MailAccount]
    messages: list[MailMessage]


def _mail_count(data: dict[str, Any]) -> int:
    """Sum of unread in the Odebrane (Inbox) folders of the accounts from the config."""
    # Unvalidated on purpose: `PrivacyGate` rejects a value that is not a count (fail-closed).
    count: int = data["unread_total"]
    return count


@dataclass(frozen=True)
class MailView:
    data: MailData
    messages: list[MailMessage]  # all of them, before trimming to api.max_items


def message_topic_id(account_id: str, message_id: str) -> str:
    """Topic ID from the Message-ID (survives a Thunderbird restart) with the account prefix.

    An `account_id` containing `/` is excluded by `ACCOUNT_ID_PATTERN`, so the first `/` ends the
    account identifier.
    """
    return f"{account_id}/{message_id}"


def gmail_inbox_url(email: str) -> str:
    return f"{GMAIL_BASE}?authuser={quote(email, safe='@')}"


def gmail_message_url(email: str, message_id: str) -> str:
    # `/` -> %2F (in a Gmail fragment it separates segments), `+` -> %2B (in a search it is a
    # space).
    return gmail_inbox_url(email) + "#search/rfc822msgid%3A" + quote(message_id, safe="")


def message_url(account: MailAccountConfig, message_id: str) -> str:
    if account.webmail == "gmail":
        # md5:... is a stand-in for a missing Message-ID header; Gmail does not know it (decision
        # 6).
        if message_id.startswith("md5:"):
            return gmail_inbox_url(account.email)
        return gmail_message_url(account.email, message_id)
    return account.webmail.url  # fixed mailbox URL (Outlook, Poczta); §17


def sender_name(author: str) -> str:
    """Sender display name, or the address when there is none (decision 4); at the end of
    `preview()`.

    `email.utils.parseaddr` is unsuitable: for `Kowalski, Jan <jan@x>` it returns `('', '')`.
    """
    text = author.strip()
    if text.endswith(">") and "<" in text:
        index = text.rfind("<")
        name = text[:index].strip()
        if len(name) >= 2 and name[0] == '"' and name[-1] == '"':
            name = name[1:-1]
        address = text[index + 1 : -1].strip()
        result = name if name else address
    else:
        result = text
    return preview(result)


def build_mail_view(state: MailState, config: MailConfig, *, max_items: int) -> MailView:
    """Topic from accounts matched by address to the config, in config order (decision 3)."""
    matched: dict[str, MailAccountConfig] = {}  # Thunderbird account id -> config account
    accounts: list[MailAccount] = []
    for cfg in config.accounts:
        key = cfg.email.casefold()
        state_account = next((a for a in state.accounts if a.email.casefold() == key), None)
        if state_account is None:
            continue  # a config account with no counterpart in Thunderbird is skipped
        matched[state_account.id] = cfg
        accounts.append(
            MailAccount(
                id=state_account.id,
                label=cfg.label,
                email=cfg.email,
                unread=state.unread_counts[state_account.id],
            )
        )
    unread_total = sum(account.unread for account in accounts)

    messages: list[MailMessage] = []
    for state_message in state.messages:
        account_cfg = matched.get(state_message.account_id)
        if account_cfg is None:
            # messages of accounts outside the config (or of further ones with the same address)
            continue
        messages.append(
            MailMessage(
                id=message_topic_id(state_message.account_id, state_message.message_id),
                account_id=state_message.account_id,
                sender=sender_name(state_message.sender),
                subject=preview(state_message.subject),
                received_at=state_message.date.astimezone(TZ),
                url=message_url(account_cfg, state_message.message_id),
            )
        )
    # Sort: date descending, ties by id ascending (two stable passes, no timestamp()).
    messages.sort(key=lambda m: m.id)
    messages.sort(key=lambda m: m.received_at, reverse=True)
    seen_ids: set[str] = set()
    deduped: list[MailMessage] = []
    for view_message in messages:
        if view_message.id in seen_ids:
            continue
        seen_ids.add(view_message.id)
        deduped.append(view_message)

    data = MailData(unread_total=unread_total, accounts=accounts, messages=deduped[:max_items])
    return MailView(data=data, messages=deduped)


def new_mail_filter(
    previous: MailState | None, current: Sequence[MailMessage]
) -> Callable[[str], bool]:
    """New-message filter (decision 7): with a full list of 50 it drops those older than the oldest.

    An older unread message that entered the list of 50 after newer ones were read is then
    remembered without an event.
    """
    if previous is None or len(previous.messages) < MAX_STATE_MESSAGES:
        return lambda _id: True
    cutoff = min(message.date for message in previous.messages)
    allowed = {message.id for message in current if message.received_at > cutoff}
    return lambda item_id: item_id in allowed


class MailSource(EventSource):
    topic = TOPIC

    def __init__(
        self,
        hub: MailHub,
        config: MailConfig,
        *,
        seen: SeenStore,
        events: EventBus,
        max_items: int,
    ) -> None:
        self._hub = hub
        self._config = config
        self._seen = seen
        self._events = events
        self._max_items = max_items
        # Last processed state: survives disconnects; a new source object starts from None.
        self._previous: MailState | None = None

    async def run(self, ctx: SourceContext) -> None:
        subscription = self._hub.subscribe()
        processed: MailState | None = None  # "the same object" only within this run() call
        try:
            while True:
                await subscription.wait()
                if not self._hub.connected:
                    ctx.fail(ErrorKind.UNAVAILABLE, NOT_CONNECTED)
                    continue
                state = self._hub.mail_state
                if state is None or state is processed:
                    continue
                processed = state
                view = build_mail_view(state, self._config, max_items=self._max_items)
                ctx.publish(view.data)
                # Right after publish, no await: events do not overtake the topic data.
                if view.messages:
                    announce_new_items(
                        self._seen,
                        self._events,
                        TOPIC,
                        [(message.id, message.subject) for message in view.messages],
                        announce=new_mail_filter(self._previous, view.messages),
                    )
                self._previous = state
        finally:
            subscription.close()
