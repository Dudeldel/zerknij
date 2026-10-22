"""The `mail` config section (spec §13, M5): Thunderbird accounts and their webmail links."""

import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator

from zerknij.core.model import Strict, custom_error
from zerknij.core.sections import SecretsModel, SectionSpec

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+$")


class WebmailUrlConfig(Strict):
    """Fixed address of a webmail inbox (Outlook, Poczta): no link to the message (§17)."""

    url: str

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        if (
            not value.startswith("https://")
            or not urlsplit(value).hostname
            or not value.isprintable()
            or " " in value
        ):
            raise custom_error(
                "mail.error.webmail_url",
                "adres webmaila musi zaczynać się od https:// i mieć nazwę hosta: {value}",
                value=repr(value),
            )
        # The address stays unchanged (the trailing `/` stays).
        return value


class MailAccountConfig(Strict):
    email: str
    label: str
    webmail: Literal["gmail"] | WebmailUrlConfig

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str) -> str:
        if EMAIL_RE.fullmatch(value) is None:
            raise custom_error(
                "mail.error.invalid_email",
                "niepoprawny adres e-mail: {value}",
                value=repr(value),
            )
        return value

    @field_validator("label")
    @classmethod
    def _check_label(cls, value: str) -> str:
        if not value.strip():
            raise custom_error("mail.error.label_blank", "label nie może być pusty")
        return value


class MailConfig(Strict):
    # Empty while the mail wizard waits for the add-on (plan note 10): the module runs, the
    # topic has no accounts.
    accounts: list[MailAccountConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_unique_emails(self) -> "MailConfig":
        seen: set[str] = set()
        for account in self.accounts:
            key = account.email.casefold()
            if key in seen:
                raise custom_error(
                    "mail.error.email_duplicate",
                    "adres e-mail powtarza się na liście: {email}",
                    email=repr(account.email),
                )
            seen.add(key)
        return self

    def account_for(self, email: str) -> MailAccountConfig | None:
        """First account whose address is equal after `casefold()`, otherwise `None`."""
        key = email.casefold()
        for account in self.accounts:
            if account.email.casefold() == key:
                return account
        return None


MAIL_SECTION: SectionSpec[MailConfig, SecretsModel] = SectionSpec(id="mail", model=MailConfig)
