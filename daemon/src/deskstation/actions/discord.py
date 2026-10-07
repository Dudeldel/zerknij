"""Akcja `discord.open`: uruchamia Discorda albo wyciąga okno działającej aplikacji."""

from deskstation.config import DiscordConfig
from deskstation.core.actions import ActionError, ActionRegistry, NoParams
from deskstation.integrations.launcher import Launcher, LaunchError

DISABLED = "Brak sekcji discord w config.yaml"


def register_discord_actions(
    registry: ActionRegistry, launcher: Launcher, config: DiscordConfig | None
) -> None:
    """Akcja jest zawsze zarejestrowana, żeby makra i ekran nie trafiały na nieznaną akcję."""

    async def open_app(_params: NoParams) -> dict[str, object]:
        if config is None:
            raise ActionError("unavailable", DISABLED)
        try:
            await launcher.launch(list(config.command), login_shell=True)
        except LaunchError as exc:
            raise ActionError("failed", f"discord.open: {exc}") from exc
        return {}

    registry.register("discord.open", NoParams, open_app)
