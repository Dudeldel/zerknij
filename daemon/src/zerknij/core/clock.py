"""Time source: real in the daemon, controlled in tests."""

from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from zerknij.platform.clock import boot_monotonic

TZ_NAME = "Europe/Warsaw"
TZ = ZoneInfo(TZ_NAME)

WEEKDAYS_SHORT_PL = ("pn", "wt", "śr", "cz", "pt", "sb", "nd")


class Clock(Protocol):
    def now(self) -> datetime: ...

    def monotonic(self) -> float: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(TZ)

    def monotonic(self) -> float:
        return boot_monotonic()
