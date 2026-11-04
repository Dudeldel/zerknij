"""`settings.open` action: the settings panel in the browser, as `zerknij settings` opens it (the
"Ustawienia daemona" macro). The daemon issues the login code itself, so no API token is needed.
"""

from zerknij.config import Config
from zerknij.core.actions import ActionError, ActionRegistry, NoParams
from zerknij.platform.launcher import AppLauncher, LaunchError
from zerknij.settings.access import PANEL_UNAVAILABLE_MESSAGE, LoginCodes, panel_available
from zerknij.ui_launch import UiLaunchError, open_settings

NO_LAUNCHER_MESSAGE = "Brak uruchamiania programów na tej platformie"


async def open_settings_panel(
    config: Config, codes: LoginCodes, launcher: AppLauncher | None
) -> None:
    """Opens the settings panel logged in with a fresh one-time code (the `settings.open` action
    and the desktop shell). Raises `ActionError`: `unavailable` (the panel cannot be reached on
    this listen address, or no launcher) or `failed` (the browser did not start)."""
    if not panel_available(config.api.host):
        raise ActionError("unavailable", PANEL_UNAVAILABLE_MESSAGE)
    if launcher is None:
        raise ActionError("unavailable", NO_LAUNCHER_MESSAGE)
    try:
        await open_settings(config, codes.issue(), launcher=launcher)
    except (LaunchError, UiLaunchError) as exc:
        raise ActionError("failed", str(exc)) from exc


def register_settings_actions(
    registry: ActionRegistry, *, config: Config, codes: LoginCodes, launcher: AppLauncher | None
) -> None:
    async def open_panel(_params: NoParams) -> dict[str, object]:
        await open_settings_panel(config, codes, launcher)
        return {}

    registry.register("settings.open", NoParams, open_panel)
