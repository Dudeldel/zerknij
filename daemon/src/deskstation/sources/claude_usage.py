"""Temat `claude_usage` (spec §7.11): limity planu Claude i statystyki z `ccusage`.

Mapowanie odpowiedzi `GET /api/oauth/usage`, potwierdzone nagraniem z pc30 (2026-10-02, plan Team):

| Pole tematu                                   | Pole odpowiedzi                                |
|-----------------------------------------------|------------------------------------------------|
| `session_5h.used_pct`, `session_5h.resets_at` | `five_hour.utilization`, `five_hour.resets_at` |
| `weekly.used_pct`, `weekly.resets_at`         | `seven_day.utilization`, `seven_day.resets_at` |

- `utilization` to procent 0–100 (`11.0` = „11% used” na claude.ai), bez przeliczania skali;
- `resets_at` to ISO 8601 z mikrosekundami i przesunięciem (`+00:00`), przeliczany do
  Europe/Warsaw;
- `weekly` to „All models” na claude.ai/settings/usage.

Pozostałe pola odpowiedzi (`seven_day_opus`, `seven_day_sonnet`, `extra_usage`, `limits[]`, `spend`
i inne) nie są mapowane ani sprawdzane (decyzja 2026-10-02). Lista `limits[]` niesie te same
procenty, ale źródłem prawdy są `five_hour` i `seven_day`.

Komunikat nierozpoznanego kształtu jest stały, a log `claude_usage_parse_error` ma tylko ścieżkę
klucza z mapowania i nazwę typu, nigdy wartości z odpowiedzi.
"""

import asyncio
import math
from datetime import datetime
from typing import Any

import structlog
from pydantic import BaseModel

from deskstation.config import ClaudeConfig
from deskstation.core.clock import TZ, Clock
from deskstation.core.errors import SourceFailure
from deskstation.core.supervisor import PollingSource
from deskstation.core.topics import ErrorKind
from deskstation.integrations.anthropic_usage import AnthropicUsageClient
from deskstation.integrations.ccusage import CcusageClient, ClaudeStats
from deskstation.integrations.claude_credentials import ensure_not_expired, read_credentials

log = structlog.get_logger(__name__)

UNRECOGNIZED_MESSAGE = "Anthropic: nierozpoznany kształt odpowiedzi limitów"

# Pole tematu -> klucz najwyższego poziomu odpowiedzi.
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
    """Limity z odpowiedzi; brakujący klucz albo `null` daje `null`, zły typ to `SourceFailure`."""
    try:
        return _parse(raw)
    except _Unrecognized as exc:
        log.warning("claude_usage_parse_error", path=exc.path, type=exc.type_name)
        raise SourceFailure(ErrorKind.INTERNAL, UNRECOGNIZED_MESSAGE) from None


class ClaudeUsageSource(PollingSource):
    """Limity co `usage_interval_s`, a w tym samym odczycie, współbieżnie, statystyki ccusage.

    Statystyki są należne przy pierwszej próbie i potem co `stats_interval_s` od poprzedniej
    próby (udanej albo nie). Ich błąd nie psuje tematu: zostają ostatnie udane albo `null`.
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
        # gather bez TaskGroup: błąd limitów nie może anulować ccusage, a anulowanie `poll`
        # (stop, limit 30 s) anuluje oba.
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
