"""`claude_usage` topic (spec §7.11): Claude plan limits and statistics from `ccusage`.

Mapping of the `GET /api/oauth/usage` response, confirmed by a recording (2026-10-02, Team plan):

| Topic field                                   | Response field                                 |
|-----------------------------------------------|------------------------------------------------|
| `session_5h.used_pct`, `session_5h.resets_at` | `five_hour.utilization`, `five_hour.resets_at` |
| `weekly.used_pct`, `weekly.resets_at`         | `seven_day.utilization`, `seven_day.resets_at` |

- `utilization` is a percentage 0-100 (`11.0` = "11% used" on claude.ai), with no scale
  conversion;
- `resets_at` is ISO 8601 with microseconds and an offset (`+00:00`), converted to
  Europe/Warsaw;
- `weekly` is "All models" on claude.ai/settings/usage.

The other response fields (`seven_day_opus`, `seven_day_sonnet`, `extra_usage`, `limits[]`,
`spend` and others) are neither mapped nor validated (decision 2026-10-02). The `limits[]` list
carries the same percentages, but the source of truth is `five_hour` and `seven_day`.

The message for an unrecognized shape is constant, and the `claude_usage_parse_error` log has
only the key path from the mapping and the type name, never values from the response.
"""

import asyncio
import math
from datetime import datetime
from typing import Any

import structlog
from pydantic import BaseModel

from zerknij.config import ClaudeConfig
from zerknij.core.clock import TZ, Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.supervisor import PollingSource
from zerknij.core.topics import ErrorKind
from zerknij.integrations.anthropic_usage import AnthropicUsageClient
from zerknij.integrations.ccusage import CcusageClient, ClaudeStats
from zerknij.integrations.claude_credentials import ensure_not_expired, read_credentials

log = structlog.get_logger(__name__)

UNRECOGNIZED_MESSAGE = "Anthropic: nierozpoznany kształt odpowiedzi limitów"

# Topic field -> top-level key of the response.
_WINDOWS = {"session_5h": "five_hour", "weekly": "seven_day"}


class UsageWindow(BaseModel):
    used_pct: float | None
    resets_at: datetime | None


class ClaudeUsageData(BaseModel):
    session_5h: UsageWindow | None
    weekly: UsageWindow | None
    stats: ClaudeStats | None


class _Unrecognized(Exception):
    def __init__(self, path: str, value: Any) -> None:
        super().__init__(path)
        self.path = path
        self.type_name = type(value).__name__


def _percent(value: Any, path: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise _Unrecognized(path, value)
    return float(value)


def _reset_time(value: Any, path: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _Unrecognized(path, value)
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise _Unrecognized(path, value) from None
    if moment.utcoffset() is None:
        raise _Unrecognized(path, value)
    return moment.astimezone(TZ)


def _window(raw: dict[str, Any], key: str) -> UsageWindow | None:
    window = raw.get(key)
    if window is None:
        return None
    if not isinstance(window, dict):
        raise _Unrecognized(key, window)
    return UsageWindow(
        used_pct=_percent(window.get("utilization"), f"{key}.utilization"),
        resets_at=_reset_time(window.get("resets_at"), f"{key}.resets_at"),
    )


def _parse(raw: Any) -> ClaudeUsageData:
    if not isinstance(raw, dict):
        raise _Unrecognized("$", raw)
    if not any(key in raw for key in _WINDOWS.values()):
        raise _Unrecognized("$", raw)
    return ClaudeUsageData(
        session_5h=_window(raw, _WINDOWS["session_5h"]),
        weekly=_window(raw, _WINDOWS["weekly"]),
        stats=None,
    )


def parse_usage(raw: Any) -> ClaudeUsageData:
    """Limits from the response; a missing key or `null` gives `null`, a bad type is
    `SourceFailure`.
    """
    try:
        return _parse(raw)
    except _Unrecognized as exc:
        log.warning("claude_usage_parse_error", path=exc.path, type=exc.type_name)
        raise SourceFailure(ErrorKind.INTERNAL, UNRECOGNIZED_MESSAGE) from None


class ClaudeUsageSource(PollingSource):
    """Limits every `usage_interval_s`, and in the same read, concurrently, ccusage statistics.

    Statistics are due on the first attempt and then every `stats_interval_s` after the previous
    attempt (successful or not). Their error does not break the topic: the last successful ones
    stay, or `null`.
    """

    topic = "claude_usage"

    def __init__(
        self,
        client: AnthropicUsageClient,
        config: ClaudeConfig,
        clock: Clock,
        *,
        stats: CcusageClient,
    ) -> None:
        self._client = client
        self._config = config
        self._clock = clock
        self._ccusage = stats
        self._stats: ClaudeStats | None = None
        self._stats_attempted_at: float | None = None

    async def poll(self) -> ClaudeUsageData:
        # gather without TaskGroup: a limits error must not cancel ccusage, and cancelling `poll`
        # (stop, 30 s limit) cancels both.
        limits, _ = await asyncio.gather(
            self._limits(), self._refresh_stats(), return_exceptions=True
        )
        if isinstance(limits, BaseException):
            raise limits
        return limits.model_copy(update={"stats": self._stats})

    def interval(self) -> float:
        return self._config.usage_interval_s

    async def _limits(self) -> ClaudeUsageData:
        credentials = read_credentials(self._config.credentials_file)
        ensure_not_expired(credentials, self._clock.now())
        raw = await self._client.fetch(credentials.access_token)
        return parse_usage(raw)

    def _stats_due(self) -> bool:
        last = self._stats_attempted_at
        return last is None or self._clock.monotonic() - last >= self._config.stats_interval_s

    async def _refresh_stats(self) -> None:
        if not self._stats_due():
            return
        self._stats_attempted_at = self._clock.monotonic()
        try:
            self._stats = await self._ccusage.stats(self._clock.now().date())
        except SourceFailure as exc:
            log.warning("claude_stats_failed", kind=str(exc.kind), error=exc.message)
        except Exception as exc:
            log.warning("claude_stats_failed", error=type(exc).__name__)
