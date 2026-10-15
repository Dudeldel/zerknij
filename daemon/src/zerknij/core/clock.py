"""Time source: real in the daemon, controlled in tests."""

import time
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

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
        # CLOCK_BOOTTIME also counts sleep time: the "once per 5 s" limit (spec §11) is wall-clock
        # time, so a refresh after wake-up is not lost.
        return time.clock_gettime(time.CLOCK_BOOTTIME)
