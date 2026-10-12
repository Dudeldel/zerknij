"""`clock` topic (spec §7.2): a read on every full minute."""

from datetime import datetime

from pydantic import BaseModel

from zerknij.core.clock import TZ_NAME, Clock
from zerknij.core.supervisor import PollingSource

WEEKDAYS_PL = ("poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela")
WEEKDAYS_SHORT_PL = ("pn", "wt", "śr", "cz", "pt", "sb", "nd")

# +50 ms: the timer fires just after the full minute, so now() in poll() is already in the new
# minute.
BOUNDARY_MARGIN_S = 0.05


class ClockData(BaseModel):
    iso: str
    date: str
    time: str
    weekday: str
    epoch: int
    tz: str


def clock_data(now: datetime) -> ClockData:
    minute = now.replace(second=0, microsecond=0)
    return ClockData(
        iso=minute.isoformat(),
        date=minute.date().isoformat(),
        time=minute.strftime("%H:%M"),
        weekday=WEEKDAYS_PL[minute.weekday()],
        epoch=int(minute.timestamp()),
        tz=TZ_NAME,
    )


class ClockSource(PollingSource):
    topic = "clock"

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._shown_epoch: int | None = None

    async def poll(self) -> ClockData:
        data = clock_data(self._clock.now())
        self._shown_epoch = data.epoch
        return data

    def interval(self) -> float:
        now = self._clock.now()
        if self._shown_epoch is not None and now.timestamp() >= self._shown_epoch + 60:
            # The minute passed between poll() and interval(): refresh right before the full minute.
            return BOUNDARY_MARGIN_S
        return 60.0 - now.second - now.microsecond / 1_000_000 + BOUNDARY_MARGIN_S
