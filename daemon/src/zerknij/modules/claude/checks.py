"""`doctor` checks of the Claude module: plan limits, ccusage and the Claude Code hooks.

They write nothing: not Claude Code's `settings.json` nor the hook script.
"""

import os
import shutil
import stat
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import httpx

from zerknij import paths
from zerknij.core.checks import Check
from zerknij.core.clock import TZ, WEEKDAYS_SHORT_PL, Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.modules import DoctorCheck
from zerknij.modules.claude import hooks
from zerknij.modules.claude.ccusage import CcusageClient
from zerknij.modules.claude.config import ClaudeConfig
from zerknij.modules.claude.usage import (
    AnthropicUsageClient,
    UsageWindow,
    ensure_not_expired,
    parse_usage,
    read_credentials,
)

MISSING = "—"
HOOKS_HINT = "(zerknij claude-hooks install)"


def _percent(window: UsageWindow | None) -> str:
    if window is None or window.used_pct is None:
        return MISSING
    return f"{window.used_pct:.0f}%"


def _reset(window: UsageWindow | None, *, with_weekday: bool) -> str:
    if window is None or window.resets_at is None:
        return MISSING
    moment = window.resets_at
    clock = moment.strftime("%H:%M")
    return f"{WEEKDAYS_SHORT_PL[moment.weekday()]} {clock}" if with_weekday else clock


def _valid_until(expires_at: datetime | None) -> str:
    if expires_at is None:
        return MISSING
    return expires_at.astimezone(TZ).strftime("%Y-%m-%d %H:%M")


async def check_claude_usage(
    config: ClaudeConfig,
    *,
    clock: Clock,
    http_factory: Callable[[], httpx.AsyncClient],
    mask: Callable[[str], None],
) -> Check:
    """One limits query; the detail consists of numbers and times, never of the token."""
    name = "claude: limity"
    try:
        credentials = read_credentials(config.credentials_file, mask=mask)
        ensure_not_expired(credentials, clock.now())
        raw = await AnthropicUsageClient(http_factory()).fetch(credentials.access_token)
        data = parse_usage(raw)
    except SourceFailure as exc:
        return Check(name, False, exc.message)
    session, weekly = data.session_5h, data.weekly
    detail = (
        f"5h: {_percent(session)} (reset {_reset(session, with_weekday=False)}), "
        f"tydzień: {_percent(weekly)} (reset {_reset(weekly, with_weekday=True)}), "
        f"token ważny do {_valid_until(credentials.expires_at)}"
    )
    return Check(name, True, detail)


async def check_ccusage(config: ClaudeConfig, *, clock: Clock) -> Check:
    name = "claude: ccusage"
    try:
        stats = await CcusageClient(config.ccusage_command).stats(clock.now().date())
    except SourceFailure as exc:
        return Check(name, False, exc.message)
    tokens = f"{stats.today.tokens:,}".replace(",", " ")
    detail = (
        f"dziś: {tokens} tokenów, ${stats.today.cost_usd:.2f}; "
        f"miesiąc: ${stats.month.cost_usd:.2f} (szacunek po cenach API)"
    )
    return Check(name, True, detail)


def _script_is_current(script: Path, expected: str) -> bool:
    try:
        with script.open("rb") as handle:
            mode = stat.S_IMODE(os.fstat(handle.fileno()).st_mode)
            return mode == hooks.SCRIPT_MODE and handle.read() == expected.encode("utf-8")
    except OSError:
        return False


def check_claude_hooks(client_url: str) -> Check:
    """Entries in `settings.json` and the script as `claude-hooks install` would leave them now."""
    name = "claude: hooki"
    # Absolute paths as in `claude-hooks install` (Claude Code runs the hook in the session
    # directory).
    script = paths.claude_hook_script().absolute()
    try:
        document = hooks.load_settings(paths.claude_settings_file())
    except hooks.HooksError as exc:
        return Check(name, False, str(exc))
    present = hooks.installed_events(document, hooks.hook_command(script))
    missing = [event for event in hooks.HOOK_EVENTS if event not in present]
    if missing:
        return Check(name, False, f"brak hooków: {', '.join(missing)} {HOOKS_HINT}")
    expected = hooks.hook_script(paths.api_token_file().absolute(), hooks.hook_url(client_url))
    if not _script_is_current(script, expected):
        return Check(name, False, f"skrypt {script} nieaktualny {HOOKS_HINT}")
    if shutil.which("curl") is None:
        return Check(name, False, "brak curl w PATH")
    return Check(name, True, f"{len(hooks.HOOK_EVENTS)} hooków, skrypt {script}")


def claude_checks(
    config: ClaudeConfig,
    *,
    clock: Clock,
    http_factory: Callable[[], httpx.AsyncClient],
    mask: Callable[[str], None],
    client_url: str,
) -> list[DoctorCheck]:
    """The module's `doctor` checks in today's order (limits, ccusage, hooks), one line each."""

    async def usage() -> list[Check]:
        return [await check_claude_usage(config, clock=clock, http_factory=http_factory, mask=mask)]

    async def ccusage() -> list[Check]:
        return [await check_ccusage(config, clock=clock)]

    async def hooks_installed() -> list[Check]:
        return [check_claude_hooks(client_url)]

    return [usage, ccusage, hooks_installed]
