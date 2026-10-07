"""Akcja `discord.open`: uruchomienie albo wyciągnięcie okna Discorda przez `Launcher`."""

from collections.abc import Mapping, Sequence

import pytest

from deskstation.actions.discord import DISABLED, register_discord_actions
from deskstation.config import DiscordConfig
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.integrations.launcher import LaunchError


class FakeLauncher:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], bool]] = []
        self.error: LaunchError | None = None

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        self.calls.append((list(argv), login_shell))
        if self.error is not None:
            raise self.error


def make_env(config: DiscordConfig | None) -> tuple[ActionRegistry, FakeLauncher]:
    registry = ActionRegistry()
    launcher = FakeLauncher()
    register_discord_actions(registry, launcher, config)  # type: ignore[arg-type]
    return registry, launcher


async def error_of(registry: ActionRegistry) -> ActionError:
    with pytest.raises(ActionError) as info:
        await registry.invoke("discord.open", {}, active=True)
    return info.value


async def test_without_section_is_unavailable() -> None:
    registry, launcher = make_env(None)
    error = await error_of(registry)
    assert error.code == "unavailable"
    assert error.message == DISABLED == "Brak sekcji discord w config.yaml"
    assert launcher.calls == []


async def test_launches_command_through_login_shell() -> None:
    registry, launcher = make_env(DiscordConfig())
    assert await registry.invoke("discord.open", {}, active=True) == {}
    assert launcher.calls == [(["discord"], True)]


async def test_launch_error_is_failed() -> None:
    registry, launcher = make_env(DiscordConfig())
    launcher.error = LaunchError("Nie znaleziono programu discord w PATH powłoki logowania")
    error = await error_of(registry)
    assert error.code == "failed"
    assert error.message == (
        "discord.open: Nie znaleziono programu discord w PATH powłoki logowania"
    )
