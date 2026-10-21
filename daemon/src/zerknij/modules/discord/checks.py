"""`doctor` line of the discord module: the bus monitor and whether Discord is running."""

from zerknij.core.checks import Check
from zerknij.core.modules import DoctorCheck
from zerknij.modules.discord.logic import DISCORD_COMM
from zerknij.platform.base import Capability
from zerknij.platform.notifications import DENIED, NotificationMonitor, NotificationMonitorError


async def check_discord(notifications: NotificationMonitor | None) -> Check:
    """Whether the session bus allows a monitor (like the `discord` source) and whether Discord
    is running.
    """
    # The loader guarantees the capability; the branch stays for direct callers and tests.
    if notifications is None:
        return Check(
            "discord.check_name",
            False,
            "check.no_capability",
            {"capability": str(Capability.NotificationMonitor)},
        )
    try:
        running = await notifications.app_running(DISCORD_COMM)
    except NotificationMonitorError as exc:
        if exc.kind == DENIED:
            return Check(
                "discord.check_name", False, "discord.check_denied", {"detail": exc.detail}
            )
        return Check("discord.check_name", False, "check.no_session_bus")
    if running:
        return Check("discord.check_name", True, "discord.check_running")
    return Check("discord.check_name", True, "discord.check_not_running")


def discord_checks(notifications: NotificationMonitor) -> list[DoctorCheck]:
    async def discord() -> list[Check]:
        return [await check_discord(notifications)]

    return [discord]
