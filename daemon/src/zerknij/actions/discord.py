"""`discord.open` action: starts Discord or raises the window of the running application."""

from zerknij.config import DiscordConfig
from zerknij.core.actions import ActionError, ActionRegistry, NoParams
from zerknij.platform.launcher import AppLauncher, LaunchError

DISABLED = "Brak sekcji discord w config.yaml"


def register_discord_actions(
    registry: ActionRegistry, launcher: AppLauncher, config: DiscordConfig | None
) -> None:
    """The action is always registered, so that macros and the display do not hit an unknown
    action.
    """

    async def open_app(_params: NoParams) -> dict[str, object]:
        if config is None:
            raise ActionError("unavailable", DISABLED)
        try:
            await launcher.launch(list(config.command), login_shell=True)
        except LaunchError as exc:
            raise ActionError("failed", f"discord.open: {exc}") from exc
        return {}

    registry.register("discord.open", NoParams, open_app)
