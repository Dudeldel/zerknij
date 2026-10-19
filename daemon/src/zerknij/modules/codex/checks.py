"""`doctor` lines of the Codex module: the program and its version, and the limits.

They start the configured program (`--version`, and one short-lived app-server for the
limits) and write nothing.
"""

from zerknij.core.checks import Check
from zerknij.core.clock import WEEKDAYS_SHORT_PL
from zerknij.core.errors import SourceFailure
from zerknij.core.modules import DoctorCheck
from zerknij.modules.codex.appserver import AppServerClient, codex_version
from zerknij.modules.codex.config import CodexConfig
from zerknij.modules.codex.usage import UsageWindow, parse_rate_limits

MISSING = "—"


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


async def check_codex_program(config: CodexConfig) -> Check:
    name = "codex: program"
    try:
        version = await codex_version(config.codex_command)
    except SourceFailure as exc:
        return Check(name, False, exc.message)
    return Check(name, True, version)


async def check_codex_usage(config: CodexConfig) -> Check:
    """One limits read; the detail consists of numbers and times, as `claude: limity`."""
    name = "codex: limity"
    client = AppServerClient(config.codex_command, codex_home=config.codex_home)
    try:
        data = parse_rate_limits(await client.rate_limits())
    except SourceFailure as exc:
        return Check(name, False, exc.message)
    five_hour, weekly = data.five_hour, data.weekly
    detail = (
        f"5h: {_percent(five_hour)} (reset {_reset(five_hour, with_weekday=False)}), "
        f"tydzień: {_percent(weekly)} (reset {_reset(weekly, with_weekday=True)})"
    )
    return Check(name, True, detail)


def codex_checks(config: CodexConfig, *, client_url: str) -> list[DoctorCheck]:
    """The module's `doctor` checks in order (program, limits), one line each.

    `client_url` is for the hook checks that come later.
    """

    async def program() -> list[Check]:
        return [await check_codex_program(config)]

    async def usage() -> list[Check]:
        return [await check_codex_usage(config)]

    return [program, usage]
