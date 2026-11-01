import time

import pytest

from zerknij.core import clock
from zerknij.core.clock import SystemClock


@pytest.mark.linux_only  # `time.CLOCK_BOOTTIME` does not exist on Windows
def test_system_clock_monotonic_counts_suspend(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def fake_gettime(clk_id: int) -> float:
        calls.append(clk_id)
        return 123.0

    monkeypatch.setattr(time, "clock_gettime", fake_gettime)
    assert SystemClock().monotonic() == 123.0
    assert calls == [time.CLOCK_BOOTTIME]


def test_system_clock_uses_boot_monotonic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "boot_monotonic", lambda: 42.5)
    assert SystemClock().monotonic() == 42.5
