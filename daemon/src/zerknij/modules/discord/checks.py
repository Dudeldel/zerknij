"""`doctor` line of the discord module: the bus monitor and whether Discord is running."""

from zerknij.core.checks import Check
from zerknij.core.modules import DoctorCheck
from zerknij.modules.discord.logic import DISCORD_COMM
from zerknij.platform.base import Capability
from zerknij.platform.notifications import DENIED, NotificationMonitor, NotificationMonitorError

NO_SESSION_BUS = "brak szyny sesji DBus"


async def check_discord(notifications: NotificationMonitor | None) -> Check:
    """Whether the session bus allows a monitor (like the `discord` source) and whether Discord
    is running.
    """
    name = "Discord"
    # The loader guarantees the capability; the branch stays for direct callers and tests.
    if notifications is None:
        return Check.plain(name, False, f"Brak {Capability.NotificationMonitor} na tej platformie")
    try:
        running = await notifications.app_running(DISCORD_COMM)
    except NotificationMonitorError as exc:
        if exc.kind == DENIED:
            return Check.plain(name, False, f"odmowa monitora szyny DBus ({exc.detail})")
        return Check.plain(name, False, NO_SESSION_BUS)
    return Check.plain(name, True, "Discord uruchomiony" if running else "Discord nie działa")


def discord_checks(notifications: NotificationMonitor) -> list[DoctorCheck]:
    async def discord() -> list[Check]:
        return [await check_discord(notifications)]

    return [discord]
