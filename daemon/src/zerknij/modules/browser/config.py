"""The `browser` config section (spec §12, §13): Chrome command, watched tabs, Meet."""

import re
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, field_validator

from zerknij.core.model import Strict, custom_error
from zerknij.core.sections import SecretsModel, SectionSpec
from zerknij.modules.browser.watch import check_pattern

# Name of a messenger in `watch` and in the `messengers` topic (M4).
MessengerApp = Literal["messenger", "whatsapp"]

# Every list pattern goes through `check_pattern`; the error lands in loc with an index
# (`...messenger.0`).
_WatchPattern = Annotated[str, AfterValidator(check_pattern)]


class BrowserWatch(Strict):
    """Patterns of tabs reported by the Chrome extension (§12, §13); lists may be empty."""

    messenger: list[_WatchPattern] = Field(
        default_factory=lambda: ["https://www.facebook.com/messages/*"]
    )
    whatsapp: list[_WatchPattern] = Field(default_factory=lambda: ["https://web.whatsapp.com/*"])


class MeetConfig(Strict):
    """Microphone and camera when auto-joining Meet (`meet.join`, §13)."""

    microphone: bool = False
    camera: bool = False


class BrowserConfig(Strict):
    # `None`: the platform's browser (`AppLauncher.browser_command`).
    chrome_command: list[str] | None = None
    watch: BrowserWatch = Field(default_factory=BrowserWatch)
    unread_regex: str = r"\((\d+)\)"
    meet: MeetConfig = Field(default_factory=MeetConfig)

    @field_validator("chrome_command")
    @classmethod
    def _check_chrome_command(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and (not value or "" in value):
            raise custom_error(
                "browser.error.chrome_command",
                "chrome_command musi być niepustą listą niepustych napisów",
            )
        return value

    @field_validator("unread_regex")
    @classmethod
    def _check_unread_regex(cls, value: str) -> str:
        try:
            pattern = re.compile(value)
        except re.error as exc:
            raise custom_error(
                "browser.error.regex_invalid",
                "niepoprawne wyrażenie regularne: {reason}",
                reason=exc.msg,
            ) from exc
        if pattern.groups < 1:
            raise custom_error(
                "browser.error.unread_regex_group",
                r"wyrażenie musi mieć grupę z liczbą, np. \((\d+)\)",
            )
        return value

    @property
    def unread_pattern(self) -> re.Pattern[str]:
        """Compiled `unread_regex`; the unread count is group 1."""
        return re.compile(self.unread_regex)


BROWSER_SECTION: SectionSpec[BrowserConfig, SecretsModel] = SectionSpec(
    id="browser", model=BrowserConfig, default_enabled=True
)
