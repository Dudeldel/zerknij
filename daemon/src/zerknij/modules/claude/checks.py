"""`doctor` checks of the Claude module: plan limits, ccusage and the Claude Code hooks.

They write nothing: not Claude Code's `settings.json` nor the hook script.
"""

import shutil
from collections.abc import Callable
from datetime import datetime

import httpx

from zerknij import paths
from zerknij.core import hook_files
from zerknij.core.checks import Check
from zerknij.core.clock import TZ, Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.i18n import Message, Param
from zerknij.core.modules import DoctorCheck
from zerknij.core.topics import ErrorKind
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
from zerknij.platform import hook_script as forwarders

MISSING = "—"

# Short weekday names by `datetime.weekday()`; literal codes, as the check-code scan requires.
WEEKDAYS = (
    Message("core.weekday_short.0"),
    Message("core.weekday_short.1"),
    Message("core.weekday_short.2"),
    Message("core.weekday_short.3"),
    Message("core.weekday_short.4"),
    Message("core.weekday_short.5"),
    Message("core.weekday_short.6"),
)


def _percent(window: UsageWindow | None) -> str:
    if window is None or window.used_pct is None:
        return MISSING
    return f"{window.used_pct:.0f}%"


def _reset(window: UsageWindow | None, *, with_weekday: bool) -> str | Message:
    if window is None or window.resets_at is None:
        return MISSING
    moment = window.resets_at
    clock = moment.strftime("%H:%M")
    if with_weekday:
        return Message("core.weekday_time", {"day": WEEKDAYS[moment.weekday()], "time": clock})
    return clock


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
    """One limits query; the detail consists of numbers and times, never of the token.

    A rate limit (HTTP 429) passes: the credentials are good, the endpoint only refuses another
    query for now (the running daemon's own queries count against it too), and the source keeps
    its last limits and retries.
    """
    try:
        credentials = read_credentials(config.credentials_file, mask=mask)
        ensure_not_expired(credentials, clock.now())
        async with http_factory() as http:  # one client per check run, closed after it
            raw = await AnthropicUsageClient(http).fetch(credentials.access_token)
        data = parse_usage(raw)
    except SourceFailure as exc:
        if exc.kind is ErrorKind.RATE_LIMIT:
            # Only the query raises it: the credentials were read and are in time.
            valid = {"valid_until": _valid_until(credentials.expires_at)}
            return Check("claude.check_name.usage", True, "claude.check.usage_rate_limited", valid)
        return Check("claude.check_name.usage", False, "check.message", {"message": exc.message})
    session, weekly = data.session_5h, data.weekly
    params = {
        "session": _percent(session),
        "session_reset": _reset(session, with_weekday=False),
        "weekly": _percent(weekly),
        "weekly_reset": _reset(weekly, with_weekday=True),
        "valid_until": _valid_until(credentials.expires_at),
    }
    return Check("claude.check_name.usage", True, "claude.check.usage", params)


async def check_ccusage(config: ClaudeConfig, *, clock: Clock) -> Check:
    try:
        stats = await CcusageClient(config.ccusage_command).stats(clock.now().date())
    except SourceFailure as exc:
        return Check("claude.check_name.ccusage", False, "check.message", {"message": exc.message})
    params = {
        "tokens": f"{stats.today.tokens:,}".replace(",", " "),
        "today_cost": f"{stats.today.cost_usd:.2f}",
        "month_cost": f"{stats.month.cost_usd:.2f}",
    }
    return Check("claude.check_name.ccusage", True, "claude.check.ccusage", params)


def check_claude_hooks(client_url: str) -> Check:
    """Entries in `settings.json` and the script as `claude-hooks install` would leave them now."""
    # Absolute paths as in `claude-hooks install` (Claude Code runs the hook in the session
    # directory).
    script = paths.claude_hook_script().absolute()
    try:
        document = hooks.load_settings(paths.claude_settings_file())
    except hooks.HooksError as exc:
        return Check("claude.check_name.hooks", False, "check.message", {"message": str(exc)})
    present = hooks.installed_events(document, hooks.hook_command(script))
    missing = [event for event in hooks.HOOK_EVENTS if event not in present]
    if missing:
        return Check(
            "claude.check_name.hooks",
            False,
            "claude.check.hooks_missing",
            {"events": missing},
            hint_code="claude.hint.hooks_install",
        )
    expected = hooks.hook_script(paths.api_token_file().absolute(), hooks.hook_url(client_url))
    if not hook_files.script_is_current(script, expected):
        return Check(
            "claude.check_name.hooks",
            False,
            "claude.check.script_outdated",
            {"script": str(script)},
            hint_code="claude.hint.hooks_install",
        )
    for program in forwarders.required_programs():
        if shutil.which(program) is None:
            return Check(
                "claude.check_name.hooks",
                False,
                "claude.check.program_missing",
                {"program": program},
            )
    params: dict[str, Param] = {"count": len(hooks.HOOK_EVENTS), "script": str(script)}
    return Check("claude.check_name.hooks", True, "claude.check.hooks_ok", params)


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
