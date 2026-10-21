"""`doctor` line of the system module: sensor, network interfaces and disk."""

import asyncio

from zerknij.core.checks import Check
from zerknij.core.modules import DoctorCheck
from zerknij.platform.base import Capability
from zerknij.platform.stats import StatsError, SystemStats


async def check_system_stats(stats: SystemStats | None) -> Check:
    """Temperature sensor, network interfaces and disk of the `system` topic (file reads in a
    thread).
    """
    # The loader guarantees the capability; the branch stays for direct callers and tests.
    if stats is None:
        return Check(
            "system.check_name",
            False,
            "check.no_capability",
            {"capability": str(Capability.SystemStats)},
        )
    try:
        detail = await asyncio.to_thread(stats.describe)
    except StatsError as exc:
        return Check("system.check_name", False, "check.message", {"message": str(exc)})
    return Check("system.check_name", True, "check.message", {"message": detail})


def system_checks(stats: SystemStats) -> list[DoctorCheck]:
    async def describe() -> list[Check]:
        return [await check_system_stats(stats)]

    return [describe]
