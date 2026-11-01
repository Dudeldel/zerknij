"""`doctor` lines of the Codex module: the program and its version, the limits, the hooks in
`hooks.json`, their trust in Codex, and the Codex daemon.

They start the configured program (`--version`, and short-lived app-servers for the limits and
`hooks/list`), make one handshake with the Codex daemon's socket, and write nothing: not
`hooks.json`, not the hook script, and never hook trust.
"""

import shutil
from pathlib import Path
from typing import Any

from zerknij import paths
from zerknij.core import hook_files
from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.i18n import Message, Param
from zerknij.core.modules import DoctorCheck
from zerknij.modules.codex import hooks
from zerknij.modules.codex.appserver import (
    APP_SERVER_TIMEOUT_S,
    BAD_RESPONSE,
    AppServerClient,
    client_version,
    codex_version,
)
from zerknij.modules.codex.config import CodexConfig
from zerknij.modules.codex.usage import UsageWindow, parse_rate_limits
from zerknij.modules.codex.watcher import daemon_socket, probe_daemon
from zerknij.platform import hook_script as forwarders
from zerknij.platform.sockets import unix_socket_clients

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
# `managed` counts as trusted: managed hooks come from an administrator's policy, the user cannot
# change their trust in `/hooks`, and the entries `codex-hooks` writes are never managed.
TRUSTED = frozenset({"trusted", "managed"})
MODIFIED = "modified"
# `hooks/list` lists user hooks for any directory (D0, L7); `/` is the one D0 tried.
TRUST_CWD = Path("/")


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


async def check_codex_program(config: CodexConfig) -> Check:
    try:
        version = await codex_version(config.codex_command)
    except SourceFailure as exc:
        return Check("codex.check_name.program", False, "check.message", {"message": exc.message})
    return Check("codex.check_name.program", True, "codex.check.version", {"version": version})


async def check_codex_usage(config: CodexConfig) -> Check:
    """One limits read; the detail consists of numbers and times, as `claude: limity`."""
    client = AppServerClient(config.codex_command, codex_home=config.codex_home)
    try:
        data = parse_rate_limits(await client.rate_limits())
    except SourceFailure as exc:
        return Check("codex.check_name.usage", False, "check.message", {"message": exc.message})
    five_hour, weekly = data.five_hour, data.weekly
    params = {
        "five_hour": _percent(five_hour),
        "five_hour_reset": _reset(five_hour, with_weekday=False),
        "weekly": _percent(weekly),
        "weekly_reset": _reset(weekly, with_weekday=True),
    }
    return Check("codex.check_name.usage", True, "codex.check.usage", params)


async def check_codex_daemon(config: CodexConfig) -> Check:
    """The Codex daemon's socket; a missing one only means Codex does not run in the background."""
    if not unix_socket_clients():
        # No Unix socket client on this system (Windows, W15's LX2): the sessions come from hooks
        # only.
        return Check("codex.check_name.daemon", True, "codex.check.daemon_skipped")
    probe = await probe_daemon(daemon_socket(config.home()), client_version=client_version())
    if probe.outcome == "connected":
        return Check("codex.check_name.daemon", True, "codex.check.daemon_connected")
    if probe.outcome == "missing":
        return Check("codex.check_name.daemon", True, "codex.check.daemon_no_socket")
    return Check(
        "codex.check_name.daemon",
        False,
        "codex.check.daemon_unresponsive",
        {"error": str(probe.error)},
    )


def _script() -> Path:
    # Absolute as in `codex-hooks install` (Codex runs the hook in the session directory).
    return paths.codex_hook_script().absolute()


def check_codex_hooks(config: CodexConfig, client_url: str) -> Check:
    """Entries in `hooks.json` and the script as `codex-hooks install` would leave them now."""
    script = _script()
    try:
        document = hooks.load_hooks(hooks.hooks_file(config.home()))
    except hooks.HooksError as exc:
        return Check("codex.check_name.hooks", False, "check.message", {"message": str(exc)})
    present = hooks.installed_events(document, script)
    missing = [event for event in hooks.HOOK_EVENTS if event not in present]
    if missing:
        return Check(
            "codex.check_name.hooks",
            False,
            "codex.check.hooks_missing",
            {"events": missing},
            hint_code="codex.hint.hooks_install",
        )
    expected = hooks.hook_script(paths.api_token_file().absolute(), hooks.hook_url(client_url))
    if not hook_files.script_is_current(script, expected):
        return Check(
            "codex.check_name.hooks",
            False,
            "codex.check.script_outdated",
            {"script": str(script)},
            hint_code="codex.hint.hooks_install",
        )
    for program in forwarders.required_programs():
        if shutil.which(program) is None:
            return Check(
                "codex.check_name.hooks", False, "codex.check.program_missing", {"program": program}
            )
    params: dict[str, Param] = {"count": len(hooks.HOOK_EVENTS), "script": str(script)}
    return Check("codex.check_name.hooks", True, "codex.check.hooks_ok", params)


def _event_names() -> dict[str, str]:
    """`hooks/list` names events in camelCase (`permissionRequest`)."""
    return {event[0].lower() + event[1:]: event for event in hooks.HOOK_EVENTS}


def _our_statuses(result: dict[str, Any], script: Path) -> dict[str, set[str]] | None:
    """The `trustStatus` values of our hooks by event; None for an unexpected shape of the
    response (`data` not a list of objects with a `hooks` list).

    Hook entries of an unexpected shape inside a `hooks` list are not ours and are skipped;
    nothing from them goes further.
    """
    data = result.get("data")
    if not isinstance(data, list):
        return None
    names = _event_names()
    statuses: dict[str, set[str]] = {}
    for listed in data:
        entries = listed.get("hooks") if isinstance(listed, dict) else None
        if not isinstance(entries, list):
            return None
        for hook in entries:
            if not isinstance(hook, dict) or hook.get("handlerType") != "command":
                continue
            event_name = hook.get("eventName")
            event = names.get(event_name) if isinstance(event_name, str) else None
            if event is None or hook.get("command") != hooks.hook_command(script, event):
                continue
            status = hook.get("trustStatus")
            statuses.setdefault(event, set()).add(status if isinstance(status, str) else "")
    return statuses


def trust_check(result: dict[str, Any], script: Path) -> Check:
    """The `codex: zaufanie hooków` line from the `result` of `hooks/list`."""
    statuses = _our_statuses(result, script)
    if statuses is None:
        return Check("codex.check_name.trust", False, "check.message", {"message": BAD_RESPONSE})
    seen = [event for event in hooks.HOOK_EVENTS if event in statuses]
    # Any other status (untrusted, or one Codex adds later) is untrusted.
    untrusted = [event for event in seen if statuses[event] - TRUSTED - {MODIFIED}]
    modified = [event for event in seen if event not in untrusted and MODIFIED in statuses[event]]
    problems: list[Message] = []
    if untrusted:
        problems.append(Message("codex.check.trust_untrusted", {"events": untrusted}))
    if modified:
        problems.append(Message("codex.check.trust_modified", {"events": modified}))
    if problems:
        # The fix text follows the problems after `; `, not one space, so it stays in the text.
        return Check(
            "codex.check_name.trust", False, "codex.check.trust_problems", {"problems": problems}
        )
    if len(seen) < len(hooks.HOOK_EVENTS):
        return Check(
            "codex.check_name.trust",
            False,
            "codex.check.hooks_not_visible",
            hint_code="codex.hint.hooks_install",
        )
    return Check("codex.check_name.trust", True, "codex.check.trust_ok", {"count": len(seen)})


async def check_codex_hook_trust(
    config: CodexConfig, *, timeout_s: float = APP_SERVER_TIMEOUT_S
) -> Check:
    """Trust as Codex reports it in `hooks/list`; zerknij never reads or writes it itself.
    `timeout_s`: the app-server's limit (shorter in the wizard's polls)."""
    client = AppServerClient(
        config.codex_command, codex_home=config.codex_home, timeout_s=timeout_s
    )
    try:
        result = await client.hooks_list(TRUST_CWD)
    except SourceFailure as exc:
        return Check("codex.check_name.trust", False, "check.message", {"message": exc.message})
    return trust_check(result, _script())


def codex_checks(config: CodexConfig, *, client_url: str) -> list[DoctorCheck]:
    """The module's `doctor` checks in order (program, limits, hooks, hook trust, daemon), one
    line each.
    """

    async def program() -> list[Check]:
        return [await check_codex_program(config)]

    async def usage() -> list[Check]:
        return [await check_codex_usage(config)]

    async def hooks_installed() -> list[Check]:
        return [check_codex_hooks(config, client_url)]

    async def hook_trust() -> list[Check]:
        return [await check_codex_hook_trust(config)]

    async def daemon() -> list[Check]:
        return [await check_codex_daemon(config)]

    return [program, usage, hooks_installed, hook_trust, daemon]
