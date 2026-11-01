"""`zerknij.platform.clock`: boot-relative monotonic time per OS."""

import time

import pytest

from zerknij.platform.clock import boot_monotonic
from zerknij.platform.windows import clock as windows_clock


@pytest.mark.linux_only
def test_linux_uses_boottime(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def fake_gettime(clk_id: int) -> float:
        calls.append(clk_id)
        return 123.0

    monkeypatch.setattr(time, "clock_gettime", fake_gettime)
    assert boot_monotonic() == 123.0
    assert calls == [time.CLOCK_BOOTTIME]


def test_windows_uses_monotonic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "monotonic", lambda: 7.5)
    assert windows_clock.boot_monotonic() == 7.5
