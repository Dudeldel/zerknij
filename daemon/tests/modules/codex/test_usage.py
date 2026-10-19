"""The `codex_usage` topic: classifying rate-limit windows and the polling source."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import structlog

from tests.helpers.fake_codex import MARKER, fake_codex_command
from zerknij.core.clock import TZ
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.modules.codex.appserver import BAD_RESPONSE, NOT_LOGGED_IN, AppServerClient
from zerknij.modules.codex.config import CodexConfig
from zerknij.modules.codex.usage import (
    FIVE_HOUR_MINS,
    WEEKLY_MINS,
    CodexUsageData,
    CodexUsageSource,
    UsageWindow,
    parse_rate_limits,
)

RECORDINGS = Path(__file__).parent / "recordings"
FIVE_HOUR_RESET = datetime(2026, 10, 19, 16, 7, 12, tzinfo=TZ)
# Across the change to winter time: +01:00.
WEEKLY_RESET = datetime(2026, 10, 26, 11, 47, 12, tzinfo=TZ)


def window(used: Any = 10, mins: Any = FIVE_HOUR_MINS, resets: Any = 1792418832) -> dict[str, Any]:
    return {"usedPercent": used, "windowDurationMins": mins, "resetsAt": resets}


def result(primary: Any, secondary: Any = None) -> dict[str, Any]:
    return {"rateLimits": {"limitId": "codex", "primary": primary, "secondary": secondary}}


def recorded_result(name: str) -> dict[str, Any]:
    for line in (RECORDINGS / f"{name}.jsonl").read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        message = entry["msg"]
        if entry["dir"] == "recv" and message.get("id") == 2 and "result" in message:
            found: dict[str, Any] = message["result"]
            return found
    raise AssertionError(name)


def test_constants() -> None:
    assert (FIVE_HOUR_MINS, WEEKLY_MINS) == (300, 10080)


@pytest.mark.parametrize(
    ("primary", "secondary", "five_hour", "weekly"),
    [
        (window(12, 300), window(40, 10080), 12.0, 40.0),
        (window(40, 10080), window(12, 300), 12.0, 40.0),
        (window(40, 10080), None, None, 40.0),
        (window(12, 300), None, 12.0, None),
        (None, None, None, None),
        (window(12, 60), window(40, 1440), None, None),
        (window(12, None), window(40, 10080), None, 40.0),
        # Two windows of one length: the first (primary) wins.
        (window(12, 300), window(99, 300), 12.0, None),
        (window(40, 10080), window(99, 10080), None, 40.0),
    ],
)
def test_classification_by_window_length(
    primary: Any, secondary: Any, five_hour: float | None, weekly: float | None
) -> None:
    data = parse_rate_limits(result(primary, secondary))
    assert (data.five_hour.used_pct if data.five_hour else None) == five_hour
    assert (data.weekly.used_pct if data.weekly else None) == weekly


def test_nulls_in_a_window() -> None:
    data = parse_rate_limits(result(window(None, 300, None)))
    assert data.five_hour == UsageWindow(used_pct=None, resets_at=None)
    assert data.weekly is None


def test_missing_window_keys_count_as_null() -> None:
    data = parse_rate_limits(result({"windowDurationMins": 10080}))
    assert data.weekly == UsageWindow(used_pct=None, resets_at=None)


def test_reset_is_in_europe_warsaw() -> None:
    data = parse_rate_limits(result(window(12, 300, 1792418832), window(0, 10080, 1793011632)))
    assert data.five_hour is not None and data.weekly is not None
    assert data.five_hour.resets_at == FIVE_HOUR_RESET
    assert data.five_hour.resets_at.isoformat() == "2026-10-19T16:07:12+02:00"
    assert data.weekly.resets_at is not None
    assert data.weekly.resets_at.isoformat() == "2026-10-26T11:47:12+01:00"


def test_float_percent_is_kept() -> None:
    data = parse_rate_limits(result(window(12.5, 300)))
    assert data.five_hour is not None and data.five_hour.used_pct == 12.5


def test_success_recording() -> None:
    data = parse_rate_limits(recorded_result("success"))
    assert data == CodexUsageData(
        five_hour=UsageWindow(used_pct=12.0, resets_at=FIVE_HOUR_RESET),
        weekly=UsageWindow(used_pct=0.0, resets_at=WEEKLY_RESET),
    )


def test_weekly_only_recording() -> None:
    data = parse_rate_limits(recorded_result("weekly_only"))
    assert data == CodexUsageData(
        five_hour=None, weekly=UsageWindow(used_pct=0.0, resets_at=WEEKLY_RESET)
    )


def test_by_limit_id_is_not_read() -> None:
    raw = result(None)
    raw["rateLimitsByLimitId"] = {"codex": {"primary": window(50, 300), "secondary": None}}
    assert parse_rate_limits(raw) == CodexUsageData(five_hour=None, weekly=None)


@pytest.mark.parametrize(
    ("raw", "path", "type_name"),
    [
        ([], "$", "list"),
        ({}, "rateLimits", "NoneType"),
        ({"rateLimits": "x"}, "rateLimits", "str"),
        (result("x"), "rateLimits.primary", "str"),
        (result(None, 5), "rateLimits.secondary", "int"),
        (result(window(True)), "rateLimits.primary.usedPercent", "bool"),
        (result(window("12")), "rateLimits.primary.usedPercent", "str"),
        (result(window(float("nan"))), "rateLimits.primary.usedPercent", "float"),
        (result(window(float("inf"))), "rateLimits.primary.usedPercent", "float"),
        (result(window(10**400)), "rateLimits.primary.usedPercent", "int"),
        (result(window(12, "300")), "rateLimits.primary.windowDurationMins", "str"),
        (result(window(12, True)), "rateLimits.primary.windowDurationMins", "bool"),
        (result(window(12, 300, "1792418832")), "rateLimits.primary.resetsAt", "str"),
        (result(window(12, 300, False)), "rateLimits.primary.resetsAt", "bool"),
        (result(window(12, 300, 1.5)), "rateLimits.primary.resetsAt", "float"),
        (result(window(12, 300, 10**20)), "rateLimits.primary.resetsAt", "int"),
        (result(None, window(12, 300, -(10**20))), "rateLimits.secondary.resetsAt", "int"),
    ],
)
def test_bad_types_are_bad_response(raw: Any, path: str, type_name: str) -> None:
    with structlog.testing.capture_logs() as logs, pytest.raises(SourceFailure) as info:
        parse_rate_limits(raw)
    assert (info.value.kind, info.value.message) == (ErrorKind.INTERNAL, BAD_RESPONSE)
    assert logs == [
        {
            "event": "codex_usage_parse_error",
            "log_level": "warning",
            "path": path,
            "type": type_name,
        }
    ]


def test_parse_error_log_has_no_values() -> None:
    with structlog.testing.capture_logs() as logs, pytest.raises(SourceFailure):
        parse_rate_limits(result(window(MARKER)))
    assert MARKER not in repr(logs)


def source(scenario: str, **config: Any) -> CodexUsageSource:
    codex = CodexConfig(codex_command=fake_codex_command(scenario), **config)
    return CodexUsageSource(AppServerClient(codex.codex_command, codex_home=None), codex)


async def test_source_publishes_both_windows() -> None:
    usage = source("success")
    assert usage.topic == "codex_usage"
    data = await usage.poll()
    assert data == CodexUsageData(
        five_hour=UsageWindow(used_pct=12.0, resets_at=FIVE_HOUR_RESET),
        weekly=UsageWindow(used_pct=0.0, resets_at=WEEKLY_RESET),
    )


async def test_source_weekly_only() -> None:
    data = await source("weekly_only").poll()
    assert data.five_hour is None
    assert data.weekly is not None and data.weekly.used_pct == 0.0


async def test_source_failure_passes_the_constant_message() -> None:
    with pytest.raises(SourceFailure) as info:
        await source("not_logged_in").poll()
    assert (info.value.kind, info.value.message) == (ErrorKind.AUTH, NOT_LOGGED_IN)


def test_source_interval_is_the_config_value() -> None:
    assert source("success").interval() == 300
    assert source("success", usage_interval_s=90).interval() == 90
