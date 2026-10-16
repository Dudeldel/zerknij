"""Pure arithmetic of the `system` topic (`modules.system.source`): CPU, network and top processes."""

import pytest

from zerknij.modules.system.source import cpu_percent, net_rates, top_cpu, top_memory
from zerknij.platform.stats import CpuTimes, ProcSample

# --- CPU ---


def test_cpu_percent_half() -> None:
    assert cpu_percent(CpuTimes(100, 1000), CpuTimes(150, 1100)) == 50


@pytest.mark.parametrize("total_delta", [0, -5])
def test_cpu_percent_without_time_passing(total_delta: int) -> None:
    assert cpu_percent(CpuTimes(100, 1000), CpuTimes(110, 1000 + total_delta)) is None


@pytest.mark.parametrize(("busy", "total", "expected"), [(1, 3, 33), (1, 200, 1), (199, 200, 100)])
def test_cpu_percent_rounds_half_up(busy: int, total: int, expected: int) -> None:
    assert cpu_percent(CpuTimes(0, 0), CpuTimes(busy, total)) == expected


def test_cpu_percent_is_clamped() -> None:
    assert cpu_percent(CpuTimes(0, 0), CpuTimes(500, 100)) == 100
    assert cpu_percent(CpuTimes(500, 1000), CpuTimes(400, 1100)) == 0


# --- network ---


def test_net_rates_single_interface() -> None:
    assert net_rates({"eth": (1000, 500)}, {"eth": (3048, 1524)}, 2.0) == (1024, 512)


def test_net_rates_counter_reset_counts_as_zero() -> None:
    assert net_rates({"eth": (1000, 500)}, {"eth": (10, 1500)}, 1.0) == (0, 1000)


def test_net_rates_ignores_interface_only_in_cur() -> None:
    cur = {"eth": (100, 100), "usb0": (999999, 999999)}
    assert net_rates({"eth": (0, 0)}, cur, 1.0) == (100, 100)


def test_net_rates_sums_interfaces() -> None:
    prev = {"a": (0, 0), "b": (0, 0)}
    cur = {"a": (100, 10), "b": (50, 5)}
    assert net_rates(prev, cur, 1.0) == (150, 15)


def test_net_rates_rounds_half_up() -> None:
    assert net_rates({"eth": (0, 0)}, {"eth": (3, 1)}, 2.0) == (2, 1)


@pytest.mark.parametrize("elapsed", [0.0, -1.0])
def test_net_rates_without_time_passing(elapsed: float) -> None:
    assert net_rates({"eth": (0, 0)}, {"eth": (10, 10)}, elapsed) is None


def test_net_rates_without_common_interfaces_is_zero() -> None:
    assert net_rates({"a": (1, 1)}, {"b": (5, 5)}, 1.0) == (0, 0)


# --- top CPU ---


def sample(name: str, ticks: int, memory: int = 0) -> ProcSample:
    return ProcSample(name, ticks, memory)


PREV = {
    (1, 10): sample("chrome", 100),
    (2, 11): sample("chrome", 50),
    (3, 12): sample("gnome-shell", 30),
}


def test_top_cpu_groups_by_name_and_counts_new_process() -> None:
    cur = {
        (1, 10): sample("chrome", 130),
        (2, 11): sample("chrome", 70),
        (3, 12): sample("gnome-shell", 40),
        (4, 20): sample("cc1", 25),
    }
    assert top_cpu(PREV, cur, 400, 3) == [("chrome", 13), ("cc1", 6), ("gnome-shell", 3)]


def test_top_cpu_ignores_old_key_missing_from_prev() -> None:
    cur = {**PREV, (5, 5): sample("old", 999)}
    assert top_cpu(PREV, cur, 400, 3) == []


def test_top_cpu_reused_pid_counts_new_process_from_zero() -> None:
    prev = {(7, 100): sample("a", 500)}
    cur = {(7, 300): sample("b", 20)}
    assert top_cpu(prev, cur, 100, 3) == [("b", 20)]


def test_top_cpu_decreasing_ticks_give_no_entry() -> None:
    assert top_cpu({(1, 10): sample("a", 100)}, {(1, 10): sample("a", 50)}, 100, 3) == []


def test_top_cpu_ties_by_name_and_limit() -> None:
    prev = {(1, 1): sample("b", 0), (2, 2): sample("a", 0), (3, 3): sample("c", 0)}
    cur = {(1, 1): sample("b", 10), (2, 2): sample("a", 10), (3, 3): sample("c", 10)}
    assert top_cpu(prev, cur, 100, 2) == [("a", 10), ("b", 10)]
    assert top_cpu(prev, cur, 100, 0) == []


def test_top_cpu_without_total_or_prev() -> None:
    cur = {(1, 10): sample("chrome", 130)}
    assert top_cpu(PREV, cur, 0, 3) == []
    assert top_cpu(PREV, cur, -5, 3) == []
    assert top_cpu({}, cur, 400, 3) == []


def test_top_cpu_group_above_hundred_percent_is_clamped() -> None:
    prev = {(1, 1): sample("a", 0), (2, 2): sample("a", 0)}
    cur = {(1, 1): sample("a", 80), (2, 2): sample("a", 80)}
    assert top_cpu(prev, cur, 100, 3) == [("a", 100)]


# --- top RAM ---


def test_top_memory_sums_and_orders() -> None:
    cur = {
        (1, 1): sample("a", 0, 100),
        (2, 2): sample("b", 0, 300),
        (3, 3): sample("a", 0, 200),
        (4, 4): sample("c", 0, 300),
        (5, 5): sample("zero", 0, 0),
    }
    assert top_memory(cur, 3) == [("a", 300), ("b", 300), ("c", 300)]
    assert top_memory(cur, 2) == [("a", 300), ("b", 300)]
    assert top_memory(cur, 10) == [("a", 300), ("b", 300), ("c", 300)]
