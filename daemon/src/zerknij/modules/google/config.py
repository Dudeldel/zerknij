"""The `google` config section (spec §13): accounts and the calendar, chat and tasks on them."""

import re
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from zerknij.core.model import Strict, custom_error, located_error
from zerknij.core.sections import SecretsModel, SectionSpec

GoogleAccountName = Literal["work", "private"]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+$")


class GoogleAccountConfig(Strict):
    email: str

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str) -> str:
        if _EMAIL_RE.fullmatch(value) is None:
            raise custom_error(
                "google.error.invalid_email",
                "niepoprawny adres e-mail: {value}",
                value=repr(value),
            )
        return value


class CalendarConfig(Strict):
    account: GoogleAccountName = "work"
    remind_minutes: list[Annotated[int, Field(ge=1, le=1440)]] = Field(
        default_factory=lambda: [5, 1]
    )

    @field_validator("remind_minutes")
    @classmethod
    def _check_remind_minutes(cls, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise custom_error(
                "google.error.remind_minutes_duplicate",
                "remind_minutes nie może zawierać powtórzeń",
            )
        return value


def _check_url_template(value: str) -> str:
    if not value.startswith("https://") or value.count("{id}") != 1:
        raise custom_error(
            "google.error.url_template",
            "adres musi zaczynać się od https:// i zawierać {id} dokładnie raz: {value}",
            value=repr(value),
        )
    return value


class ChatConfig(Strict):
    account: GoogleAccountName = "work"
    interval_s: float = Field(default=60, ge=30)
    lookback_days: int = Field(default=7, ge=1, le=30)
    url_space: str = "https://chat.google.com/app/chat/{id}"
    url_dm: str = "https://chat.google.com/app/chat/{id}"

    @field_validator("url_space", "url_dm")
    @classmethod
    def _check_urls(cls, value: str) -> str:
        return _check_url_template(value)


class TasksConfig(Strict):
    account: GoogleAccountName = "private"
    # Google Tasks list titles or "all".
    lists: Literal["all"] | list[str] = "all"
    interval_s: float = Field(default=300, ge=60)

    @field_validator("lists")
    @classmethod
    def _check_lists(cls, value: Literal["all"] | list[str]) -> Literal["all"] | list[str]:
        if isinstance(value, list) and (not value or any(not name.strip() for name in value)):
            raise custom_error(
                "google.error.lists",
                'lists to "all" albo niepusta lista niepustych tytułów list',
            )
        return value


class GoogleSection(Strict):
    """Google accounts and the calendar, chat and tasks read from them."""

    # Absent next to calendar, chat or tasks is reported by the account check below (it
    # names the missing account); an explicit mapping needs at least one account.
    accounts: dict[GoogleAccountName, GoogleAccountConfig] = Field(
        default_factory=dict, min_length=1
    )
    calendar: CalendarConfig | None = None
    chat: ChatConfig | None = None
    tasks: TasksConfig | None = None

    @model_validator(mode="after")
    def _check_google_accounts(self) -> "GoogleSection":
        # Each error is placed at the field it is about (e.g. `google.calendar.account`).
        errors: list[tuple[tuple[str, ...], PydanticCustomError]] = [
            (
                (name, "account"),
                custom_error(
                    "google.error.account_missing",
                    "konto {account} nie ma wpisu w google.accounts",
                    account=section.account,
                ),
            )
            for name, section in (
                ("calendar", self.calendar),
                ("chat", self.chat),
                ("tasks", self.tasks),
            )
            if section is not None and section.account not in self.accounts
        ]
        parts = (self.calendar, self.chat, self.tasks)
        if not errors and not self.accounts and parts == (None, None, None):
            # An empty section: the same error as a required field.
            errors.append((("accounts",), PydanticCustomError("missing", "Field required")))
        if errors:
            raise located_error(type(self).__name__, *errors)
        return self


GOOGLE_SECTION: SectionSpec[GoogleSection, SecretsModel] = SectionSpec(
    id="google", model=GoogleSection
)
