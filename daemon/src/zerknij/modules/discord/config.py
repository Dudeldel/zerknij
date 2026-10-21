"""The `discord` config section: the argv of the `discord.open` action."""

from pydantic import Field, field_validator

from zerknij.core.model import Strict, custom_error
from zerknij.core.sections import SecretsModel, SectionSpec


class DiscordConfig(Strict):
    """Discord (snap): argv of the `discord.open` action; notifications and the counter come from
    the session bus.
    """

    command: list[str] = Field(default_factory=lambda: ["discord"])

    @field_validator("command")
    @classmethod
    def _check_command(cls, value: list[str]) -> list[str]:
        if not value or any(not part or "\0" in part for part in value):
            raise custom_error(
                "discord.error.command",
                "discord.command musi być niepustą listą niepustych napisów bez znaku NUL",
            )
        return value


DISCORD_SECTION: SectionSpec[DiscordConfig, SecretsModel] = SectionSpec(
    id="discord", model=DiscordConfig
)
