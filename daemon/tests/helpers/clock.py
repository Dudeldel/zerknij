"""Sterowany zegar do testów."""

from datetime import UTC, datetime, timedelta

from deskstation.core.clock import TZ, SystemClock

DEFAULT_START = datetime(2026, 9, 29, 10, 20, 6, tzinfo=TZ)


class FakeClock:
    def __init__(self, start: datetime = DEFAULT_START) -> None:
        self._now = start
        self._monotonic = 1000.0

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return self._monotonic

    def advance(self, seconds: float) -> None:
        self._now = (self._now.astimezone(UTC) + timedelta(seconds=seconds)).astimezone(
            self._now.tzinfo
        )
        self._monotonic += seconds


class PinnedClock:
    """`now()` zamrożone na stałą chwilę, `monotonic()` prawdziwe (limity czasu daemona działają)."""

    def __init__(self, now: datetime) -> None:
        self._now = now
        self._system = SystemClock()

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return self._system.monotonic()
