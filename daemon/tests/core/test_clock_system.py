import time

import pytest

from deskstation.core.clock import SystemClock


def test_system_clock_monotonic_counts_suspend(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def fake_gettime(clk_id: int) -> float:
        calls.append(clk_id)
        return 123.0

    monkeypatch.setattr(time, "clock_gettime", fake_gettime)
    assert SystemClock().monotonic() == 123.0
    assert calls == [time.CLOCK_BOOTTIME]
