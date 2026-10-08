"""Temat `mail` (spec §5.4, §7.6): stan poczty z `MailHub`, linki webmaila i `new_item`.

Źródło zdarzeniowe czeka na zmiany huba Thunderbirda, buduje temat z kont dopasowanych po
adresie do `mail.accounts` i ogłasza nowe wiadomości przez `SeenStore`. Treść poczty (temat,
nadawca, adres, Message-ID) nie trafia do logów (spec §12); robi to już hub i `announce_new_items`.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from deskstation.config import MailAccountConfig, MailConfig
from deskstation.core.clock import TZ
from deskstation.core.events import EventBus
from deskstation.core.seen import SeenStore
from deskstation.core.supervisor import EventSource, SourceContext
from deskstation.core.topics import ErrorKind
from deskstation.hubs.mail import MAX_STATE_MESSAGES, MailHub, MailState
from deskstation.sources.new_items import announce_new_items
from deskstation.sources.preview import preview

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
    # `from` to słowo kluczowe Pythona: w modelu `sender`, w JSON `from` (temat i schemat).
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


@dataclass(frozen=True)
class MailView:
    data: MailData
    messages: list[MailMessage]  # wszystkie, przed przycięciem do api.max_items


def message_topic_id(account_id: str, message_id: str) -> str:
    """ID w temacie z Message-ID (przeżywa restart Thunderbirda) z prefiksem konta.

    `account_id` z `/` jest wykluczony przez `ACCOUNT_ID_PATTERN`, więc pierwszy `/` kończy
    identyfikator konta.
    """
    return f"{account_id}/{message_id}"


def gmail_inbox_url(email: str) -> str:
    return f"{GMAIL_BASE}?authuser={quote(email, safe='@')}"


def gmail_message_url(email: str, message_id: str) -> str:
    # `/` -> %2F (we fragmencie Gmaila rozdziela segmenty), `+` -> %2B (w wyszukiwaniu to spacja).
    return gmail_inbox_url(email) + "#search/rfc822msgid%3A" + quote(message_id, safe="")


def message_url(account: MailAccountConfig, message_id: str) -> str:
    if account.webmail == "gmail":
        # md5:… to zastępnik braku nagłówka Message-ID; Gmail go nie zna (decyzja 6).
        if message_id.startswith("md5:"):
            return gmail_inbox_url(account.email)
        return gmail_message_url(account.email, message_id)
    return account.webmail.url  # stały adres skrzynki (Outlook, o2); §17


def sender_name(author: str) -> str:
    """Nazwa wyświetlana nadawcy, a bez niej adres (decyzja 4); na końcu `preview()`.

    `email.utils.parseaddr` się nie nadaje: dla `Kowalski, Jan <jan@x>` zwraca `('', '')`.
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
    """Temat z kont dopasowanych po adresie do configu, w kolejności configu (decyzja 3)."""
    matched: dict[str, MailAccountConfig] = {}  # id konta Thunderbirda -> konto configu
    accounts: list[MailAccount] = []
    for cfg in config.accounts:
        key = cfg.email.casefold()
        state_account = next((a for a in state.accounts if a.email.casefold() == key), None)
        if state_account is None:
            continue  # konto configu bez odpowiednika w Thunderbirdzie pomijane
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
            continue  # wiadomości kont spoza configu (albo kolejnych o tym samym adresie)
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
    # Sort: data malejąco, przy remisie id rosnąco (dwa przebiegi stabilne, bez timestamp()).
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
    """Filtr nowych wiadomości (decyzja 7): przy pełnej liście 50 odrzuca starsze niż najstarsza.

    Starsza nieprzeczytana, która weszła do listy 50 po przeczytaniu nowszych, jest wtedy
    zapamiętana bez zdarzenia.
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
        # Ostatni przetworzony stan: żyje przez rozłączenia; nowy obiekt źródła zaczyna od None.
        self._previous: MailState | None = None

    async def run(self, ctx: SourceContext) -> None:
        subscription = self._hub.subscribe()
        processed: MailState | None = None  # „ten sam obiekt" tylko w tym wywołaniu run()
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
                # Zaraz po publish, bez await: zdarzenia nie wyprzedzą danych tematu.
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
