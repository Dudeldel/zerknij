"""The Discord wizard (plan S20): whether the session bus allows the monitor and Discord runs
(the `doctor` line), then a save, which turns the module on (it is off by default)."""

from zerknij.core.setup import CheckStep, SaveStep, SetupContext, SetupSpec, StepOutcome
from zerknij.modules.discord.checks import check_discord

__all__ = ["DISCORD_SETUP", "check_running"]


async def check_running(ctx: SetupContext) -> StepOutcome:
    """The `doctor` line on the daemon's platform: passes when it is ✔ (Discord not running is
    ✔ too, the module shows data once it starts)."""
    line = await check_discord(ctx.platform.notifications)
    return StepOutcome(ok=line.ok, lines=(line,))


DISCORD_SETUP = SetupSpec(steps=(CheckStep("running", check_running), SaveStep("save")))
