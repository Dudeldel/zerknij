from datetime import datetime, timedelta

import pytest

from deskstation.core.clock import TZ
from deskstation.sources.clock import ClockSource, clock_data
from tests.helpers.clock import FakeClock


def test_clock_data_has_polish_weekday_and_full_minute() -> None:
    data = clock_data(datetime(2026, 9, 29, 10, 20, 6, 123456, tzinfo=TZ))
    assert data.weekday == "wtorek"
    assert data.time == "10:20"
    assert data.date == "2026-09-29"
    assert data.iso == "2026-09-29T10:20:00+02:00"
    assert data.epoch == int(datetime(2026, 9, 29, 10, 20, tzinfo=TZ).timestamp())
    assert data.tz == "Europe/Warsaw"


def test_interval_aligns_to_next_full_minute() -> None:
    clock = FakeClock(datetime(2026, 9, 29, 10, 20, 6, 500000, tzinfo=TZ))
    assert ClockSource(clock).interval() == pytest.approx(53.55)


async def test_poll_uses_clock() -> None:
    clock = FakeClock(datetime(2026, 10, 4, 23, 59, 59, tzinfo=TZ))
    data = await ClockSource(clock).poll()
    assert (data.weekday, data.time) == ("niedziela", "23:59")


async def test_poll_straddling_minute_polls_again_at_once() -> None:
    clock = FakeClock(datetime(2026, 9, 29, 10, 20, 59, 999500, tzinfo=TZ))
    source = ClockSource(clock)
    assert (await source.poll()).time == "10:20"
    clock.advance(0.001)  # publikacja skończyła się po pełnej minucie
    assert source.interval() == pytest.approx(0.05)


def test_weekday_names_for_a_whole_week() -> None:
    monday = datetime(2026, 9, 28, 12, 0, tzinfo=TZ)
    names = [clock_data(monday + timedelta(days=i)).weekday for i in range(7)]
    assert names == ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]


@pytest.mark.parametrize(
    ("second", "microsecond", "expected"), [(0, 0, 60.05), (59, 999_999, 0.050001)]
)
def test_interval_at_minute_edges(second: int, microsecond: int, expected: float) -> None:
    clock = FakeClock(datetime(2026, 9, 29, 10, 20, second, microsecond, tzinfo=TZ))
    assert ClockSource(clock).interval() == pytest.approx(expected)


def test_clock_data_keeps_offset_in_repeated_autumn_hour() -> None:
    first = clock_data(datetime(2026, 10, 25, 2, 30, 15, tzinfo=TZ))
    second = clock_data(datetime(2026, 10, 25, 2, 30, 15, fold=1, tzinfo=TZ))
    assert (first.iso, second.iso) == ("2026-10-25T02:30:00+02:00", "2026-10-25T02:30:00+01:00")
    assert second.epoch - first.epoch == 3600


def test_advance_across_spring_dst_boundary() -> None:
    clock = FakeClock(datetime(2026, 3, 29, 1, 59, 30, tzinfo=TZ))
    clock.advance(60)
    assert clock.now().isoformat() == "2026-03-29T03:00:30+02:00"
