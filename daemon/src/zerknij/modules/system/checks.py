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
    name = "statystyki komputera"
    # The loader guarantees the capability; the branch stays for direct callers and tests.
    if stats is None:
        return Check.plain(name, False, f"Brak {Capability.SystemStats} na tej platformie")
    try:
        detail = await asyncio.to_thread(stats.describe)
    except StatsError as exc:
        return Check.plain(name, False, str(exc))
    return Check.plain(name, True, detail)


def system_checks(stats: SystemStats) -> list[DoctorCheck]:
    async def describe() -> list[Check]:
        return [await check_system_stats(stats)]

    return [describe]
