"""Thunderbird hub (spec §4.1, §8.2): accepts `mail_state`, validates, keeps the last state.

Mail content (subject, sender, address, Message-ID) is carried by the `mail_state` frame. Neither
the frame nor the pydantic `ValidationError` (it contains `input_value`) may reach the logs (spec
§12), so a validation error records only constants (`ext`, `type`, `reason`). The hub has no
commands (§8.2).
"""

from datetime import UTC, datetime
from typing import Annotated, Any

import structlog
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    ValidationError,
    field_validator,
    model_validator,
)

from zerknij.core.clock import Clock
from zerknij.hubs.base import ExtensionHub

log = structlog.get_logger(__name__)

MAIL_STATE_TYPE = "mail_state"
MAX_STATE_ACCOUNTS = 100
MAX_STATE_MESSAGES = 50
MAX_TEXT_CHARS = 300
MAX_MESSAGE_ID_CHARS = 998
MAX_EMAIL_CHARS = 320
ACCOUNT_ID_PATTERN = r"^[A-Za-z0-9_.-]{1,64}$"
MIN_DATE_YEAR = 1
MAX_DATE_YEAR = 9998


class MailStateAccount(BaseModel):
    # Unknown fields ignored (the extension may be newer than the daemon), without type coercion.
    model_config = ConfigDict(extra="ignore")

    id: StrictStr = Field(pattern=ACCOUNT_ID_PATTERN)
    name: StrictStr = Field(max_length=MAX_TEXT_CHARS)
    email: StrictStr = Field(min_length=1, max_length=MAX_EMAIL_CHARS)


class MailStateMessage(BaseModel):
    # `from` is a Python keyword: in JSON under `from`, in the model as `sender`.
    model_config = ConfigDict(
        extra="ignore",
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
    )

    tb_id: StrictInt = Field(ge=1)
    message_id: StrictStr = Field(min_length=1, max_length=MAX_MESSAGE_ID_CHARS)
    account_id: StrictStr = Field(pattern=ACCOUNT_ID_PATTERN)
    sender: StrictStr = Field(
        validation_alias="from", serialization_alias="from", max_length=MAX_TEXT_CHARS
    )
    subject: StrictStr = Field(max_length=MAX_TEXT_CHARS)
    date: AwareDatetime

    @field_validator("date", mode="before")
    @classmethod
    def _date_is_str(cls, value: Any) -> Any:
        # Lax `AwareDatetime` would also accept a number (a Unix timestamp); we allow only a string.
        if not isinstance(value, str):
            raise ValueError("date musi być napisem ISO 8601 ze strefą")
        return value

    @field_validator("date", mode="after")
    @classmethod
    def _date_in_range(cls, value: datetime) -> datetime:
        # Year after conversion to UTC: year 9999 breaks `astimezone` when the topic is built.
        try:
            year = value.astimezone(UTC).year
        except (OverflowError, OSError, ValueError):
            raise ValueError("date poza zakresem") from None
        if not (MIN_DATE_YEAR <= year <= MAX_DATE_YEAR):
            raise ValueError("date poza zakresem lat")
        return value


class MailState(BaseModel):
    model_config = ConfigDict(extra="ignore")

    accounts: list[MailStateAccount] = Field(max_length=MAX_STATE_ACCOUNTS)
    unread_counts: dict[str, Annotated[StrictInt, Field(ge=0)]]
    messages: list[MailStateMessage] = Field(max_length=MAX_STATE_MESSAGES)

    @model_validator(mode="after")
    def _check_consistency(self) -> "MailState":
        ids = [account.id for account in self.accounts]
        if len(set(ids)) != len(ids):
            raise ValueError("powtórzone id konta")
        id_set = set(ids)
        for account_id in id_set:
            if account_id not in self.unread_counts:
                raise ValueError("konto bez wpisu w unread_counts")
        for message in self.messages:
            if message.account_id not in id_set:
                raise ValueError("wiadomość z account_id spoza accounts")
        return self


class MailHub(ExtensionHub):
    """Thunderbird extension hub; keeps the last `mail_state` of the current connection."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(name="thunderbird", label="Thunderbird", clock=clock)
        self._mail_state: MailState | None = None

    @property
    def mail_state(self) -> MailState | None:
        return self._mail_state

    def on_message(self, type: str, payload: dict[str, Any]) -> None:
        if type != MAIL_STATE_TYPE:
            super().on_message(type, payload)
            return
        try:
            state = MailState.model_validate(payload)
        except ValidationError:
            # Without the frame or exception content: it is mail content (spec §12).
            log.warning("ext_bad_frame", ext=self.name, type=MAIL_STATE_TYPE, reason="fields")
            return
        self._mail_state = state
        self.notify()

    def on_connected(self) -> None:
        # Old data does not come back as fresh (foundation contract); `notify()` is called by the
        # database.
        self._mail_state = None

    def on_disconnected(self) -> None:
        self._mail_state = None
