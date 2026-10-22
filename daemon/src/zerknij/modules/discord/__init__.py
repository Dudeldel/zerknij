"""Discord: the volatile `discord` topic from app notifications and the `discord.open` action."""

from zerknij.core.modules import Module, ModuleContext, ModuleParts, TopicSpec
from zerknij.core.sections import SecretsModel
from zerknij.modules.discord.actions import register_discord_actions
from zerknij.modules.discord.checks import discord_checks
from zerknij.modules.discord.config import DISCORD_SECTION, DiscordConfig
from zerknij.modules.discord.logic import DiscordData
from zerknij.modules.discord.setup import DISCORD_SETUP
from zerknij.modules.discord.source import DiscordSource
from zerknij.platform.base import Capability

__all__ = ["DISCORD_SECTION", "MODULE"]


def _build(ctx: ModuleContext[DiscordConfig, SecretsModel]) -> ModuleParts:
    monitor = ctx.platform.notifications
    launcher = ctx.platform.launcher
    assert monitor is not None and launcher is not None  # `requires_platform`
    register_discord_actions(ctx.registry, launcher, ctx.config)
    return ModuleParts(
        sources=[DiscordSource(max_items=ctx.max_items, monitor=monitor)],
        checks=discord_checks(monitor),
    )


MODULE: Module[DiscordConfig, SecretsModel] = Module(
    id="discord",
    name="Discord",
    package=__name__,
    section=DISCORD_SECTION,
    build=_build,
    # While locked only the counter from LauncherEntry (without it the sum of the conversations'
    # `unread`) is shown, when `privacy.show_counts` is on; the list lives only in memory.
    topics=(
        TopicSpec(
            "discord",
            DiscordData,
            lock="counter",
            count=lambda data: data["unread"],
            volatile=True,
        ),
    ),
    requires_platform=frozenset({Capability.NotificationMonitor, Capability.AppLauncher}),
    setup=DISCORD_SETUP,
)
