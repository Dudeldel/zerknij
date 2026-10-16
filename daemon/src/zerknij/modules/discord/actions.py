"""`discord.open` action: starts Discord or raises the window of the running application."""

from zerknij.core.actions import ActionError, ActionRegistry, NoParams
from zerknij.modules.discord.config import DiscordConfig
from zerknij.platform.launcher import AppLauncher, LaunchError


def register_discord_actions(
    registry: ActionRegistry, launcher: AppLauncher, config: DiscordConfig
) -> None:
    async def open_app(_params: NoParams) -> dict[str, object]:
        try:
            await launcher.launch(list(config.command), login_shell=True)
        except LaunchError as exc:
            raise ActionError("failed", f"discord.open: {exc}") from exc
        return {}

    registry.register("discord.open", NoParams, open_app)
