"""`doctor` line of the tray module: whether the desktop shows tray icons."""

from zerknij.core.checks import Check
from zerknij.core.modules import DoctorCheck
from zerknij.platform.tray import TrayIcon


async def check_tray_host(tray: TrayIcon) -> Check:
    """Always ok: a missing host is a desktop setting, not a daemon fault."""
    problem = await tray.host_problem()
    if problem is None:
        return Check("tray.check_name", True, "tray.check.ok")
    return Check("tray.check_name", True, "tray.check.problem", {"reason": problem})


def tray_checks(tray: TrayIcon) -> list[DoctorCheck]:
    async def host() -> list[Check]:
        return [await check_tray_host(tray)]

    return [host]
