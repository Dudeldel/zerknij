"""The `codex_usage` topic: Codex plan limits from `account/rateLimits/read`.

Mapping of the result (codex-cli 0.159.3): `rateLimits.primary` and `rateLimits.secondary` are
windows `{usedPercent, windowDurationMins, resetsAt}`. A window is classified by its length, not
by its slot (an account may have only the weekly window, as `primary`): 300 minutes is
`five_hour`, 10080 is `weekly`, any other length or a null one is ignored, and of two windows of
one length the first (primary) wins. `rateLimitsByLimitId` and the other keys are not read.

- `usedPercent` is a percentage 0-100, kept as it is;
- `resetsAt` is Unix seconds, converted to Europe/Warsaw.

The model is part of the protocol: after changing it, regenerate `protocol/schema.json` and
update the samples and the display. A wrong type anywhere is `BAD_RESPONSE`, and the
`codex_usage_parse_error` log has only the key path and the type name, never values.
"""

import math
from datetime import datetime
from typing import Any

import structlog
from pydantic import BaseModel

from zerknij.core.clock import TZ
from zerknij.core.errors import SourceFailure
from zerknij.core.supervisor import PollingSource
from zerknij.core.topics import ErrorKind
from zerknij.modules.codex.appserver import BAD_RESPONSE, AppServerClient
from zerknij.modules.codex.config import CodexConfig

log = structlog.get_logger(__name__)

TOPIC = "codex_usage"
FIVE_HOUR_MINS = 300
WEEKLY_MINS = 10080
_SLOTS = ("primary", "secondary")


class UsageWindow(BaseModel):
    used_pct: float | None
    resets_at: datetime | None


class CodexUsageData(BaseModel):
    five_hour: UsageWindow | None
    weekly: UsageWindow | None


class _Unrecognized(Exception):
    def __init__(self, path: str, value: Any) -> None:
        super().__init__(path)
        self.path = path
        self.type_name = type(value).__name__


def _percent(value: Any, path: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _Unrecognized(path, value)
    try:
        percent = float(value)
    except OverflowError:  # an integer beyond the float range
        raise _Unrecognized(path, value) from None
    if not math.isfinite(percent):
        raise _Unrecognized(path, value)
    return percent


def _reset_time(value: Any, path: str) -> datetime | None:
    if value is None:
        return None
    if type(value) is not int:
        raise _Unrecognized(path, value)
    try:
        return datetime.fromtimestamp(value, TZ)
    except (OverflowError, OSError, ValueError):
        raise _Unrecognized(path, value) from None


def _window_length(value: Any, path: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int:
        raise _Unrecognized(path, value)
    return value


def _parse(result: Any) -> CodexUsageData:
    if not isinstance(result, dict):
        raise _Unrecognized("$", result)
    limits = result.get("rateLimits")
    if not isinstance(limits, dict):
        raise _Unrecognized("rateLimits", limits)
    windows: dict[int, UsageWindow] = {}
    for slot in _SLOTS:
        path = f"rateLimits.{slot}"
        raw = limits.get(slot)
        if raw is None:
            continue
        if not isinstance(raw, dict):
            raise _Unrecognized(path, raw)
        length = _window_length(raw.get("windowDurationMins"), f"{path}.windowDurationMins")
        window = UsageWindow(
            used_pct=_percent(raw.get("usedPercent"), f"{path}.usedPercent"),
            resets_at=_reset_time(raw.get("resetsAt"), f"{path}.resetsAt"),
        )
        if length is not None:
            windows.setdefault(length, window)
    return CodexUsageData(five_hour=windows.get(FIVE_HOUR_MINS), weekly=windows.get(WEEKLY_MINS))


def parse_rate_limits(result: Any) -> CodexUsageData:
    """The topic from the `account/rateLimits/read` result; a wrong type is `SourceFailure`."""
    try:
        return _parse(result)
    except _Unrecognized as exc:
        log.warning("codex_usage_parse_error", path=exc.path, type=exc.type_name)
        raise SourceFailure(ErrorKind.INTERNAL, BAD_RESPONSE) from None


class CodexUsageSource(PollingSource):
    """One short-lived app-server every `usage_interval_s`."""

    topic = TOPIC

    def __init__(self, client: AppServerClient, config: CodexConfig) -> None:
        self._client = client
        self._config = config

    async def poll(self) -> CodexUsageData:
        return parse_rate_limits(await self._client.rate_limits())

    def interval(self) -> float:
        return self._config.usage_interval_s
