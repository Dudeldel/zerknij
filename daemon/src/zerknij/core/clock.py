"""Źródło czasu: prawdziwe w daemonie, sterowane w testach."""

import time
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

TZ_NAME = "Europe/Warsaw"
TZ = ZoneInfo(TZ_NAME)


class Clock(Protocol):
    def now(self) -> datetime: ...

    def monotonic(self) -> float: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(TZ)

    def monotonic(self) -> float:
        # CLOCK_BOOTTIME liczy też czas uśpienia: limit „raz na 5 s” (spec §11) to czas
        # rzeczywisty, więc odświeżenie po wybudzeniu nie przepada.
        return time.clock_gettime(time.CLOCK_BOOTTIME)
