"""The settings panel's Claude wizard (plan S18): a check of the plan limits and ccusage, the hooks
installed as `zerknij claude-hooks install` does, and a wait for the first hook event.

There is no `save` step: the module is on by default, so it runs while the wizard waits (the panel
opens the wizard from the module's card, not when the module is switched on). A section switched
off with `enabled: false` leaves the wait with a line saying the module does not run.
"""

import asyncio
import dataclasses
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from zerknij import paths
from zerknij.core.checks import Check
from zerknij.core.clock import TZ
from zerknij.core.setup import (
    ActionStep,
    CheckStep,
    SetupContext,
    SetupSpec,
    StepOutcome,
    WaitOutcome,
    WaitStep,
)
from zerknij.modules.claude import hooks
from zerknij.modules.claude.checks import check_ccusage, check_claude_usage
from zerknij.modules.claude.config import ClaudeConfig
from zerknij.modules.claude.sessions import ClaudeSessionsSource

__all__ = ["CLAUDE_SETUP", "ClaudeSetupState", "check", "first_event", "install_hooks"]

HOOKS_NAME = "claude.check_name.hooks"


@dataclass(frozen=True)
class ClaudeSetupState:
    """What the running module gives its wizard (`ModuleParts.setup_state`): the sessions source
    (the time of the last hook) and the daemon's log masker for the token the check reads."""

    sessions: ClaudeSessionsSource
    mask: Callable[[str], None]


def _no_mask(_value: str) -> None:
    """Without the running module there is no masker to add the token to; the check logs nothing
    of it anyway (its errors are constants)."""


async def check(ctx: SetupContext) -> StepOutcome:
    """The `doctor` lines `claude: limity` and `claude: ccusage`, with the drafted section.

    The step passes on the limits: statistics are optional (the limits keep working without
    ccusage), so a failed ccusage line only points at the form.
    """
    config = ClaudeConfig.model_validate(dict(ctx.draft))
    mask = ctx.state.mask if isinstance(ctx.state, ClaudeSetupState) else _no_mask
    # At once: up to ~10 s for the limits and ~22 s for ccusage would overrun the engine's 30 s
    # one after the other. Each turns its expected failures into a line.
    usage, ccusage = await asyncio.gather(
        check_claude_usage(config, clock=ctx.clock, http_factory=ctx.http, mask=mask),
        check_ccusage(config, clock=ctx.clock),
    )
    lines = tuple(
        line if line.ok else dataclasses.replace(line, hint_code="claude.hint.form")
        for line in (usage, ccusage)
    )
    return StepOutcome(ok=usage.ok, lines=lines)


async def install_hooks(ctx: SetupContext) -> StepOutcome:
    """`zerknij claude-hooks install`: the entries in Claude Code's `settings.json` and the hook
    script posting to this daemon (`ctx.client_url`)."""
    settings = paths.claude_settings_file()
    # Absolute paths, as the command writes them: Claude Code runs the hook in the session
    # directory.
    script = paths.claude_hook_script().absolute()
    try:
        # File reads and writes off the daemon's event loop.
        result = await asyncio.to_thread(
            hooks.install,
            settings,
            script,
            token_file=paths.api_token_file().absolute(),
            url=hooks.hook_url(ctx.client_url),
            now=ctx.clock.now(),
        )
    except hooks.HooksError as exc:
        # Its text never quotes the file's content (`core/hook_files.py`).
        return StepOutcome(
            ok=False, lines=(Check(HOOKS_NAME, False, "check.message", {"message": str(exc)}),)
        )
    lines: list[Check] = []
    if result.added_events:
        params = {"settings": str(settings), "events": list(result.added_events)}
        lines.append(Check(HOOKS_NAME, True, "claude.check.hooks_added", params))
    else:
        lines.append(
            Check(HOOKS_NAME, True, "claude.check.hooks_present", {"settings": str(settings)})
        )
    if result.backup is not None:
        lines.append(
            Check(HOOKS_NAME, True, "claude.check.hooks_backup", {"path": str(result.backup)})
        )
    lines.append(Check(HOOKS_NAME, True, "claude.check.hook_script", {"script": str(script)}))
    return StepOutcome(ok=True, lines=tuple(lines))


def _started_at(ctx: SetupContext) -> datetime:
    """`inputs.started_at` (when the panel entered the wait, ISO 8601 with a zone); ValueError
    otherwise (the engine shows it as the step's failure)."""
    text = ctx.inputs.get("started_at")
    if not isinstance(text, str):
        raise ValueError("started_at is missing")
    started = datetime.fromisoformat(text)
    if started.tzinfo is None:
        raise ValueError("started_at has no time zone")
    return started


async def first_event(ctx: SetupContext) -> WaitOutcome:
    """Done when a hook arrived at or after the moment the panel began to wait."""
    if not isinstance(ctx.state, ClaudeSetupState):
        line = Check(
            "check_name.module", False, "claude.check.not_running", name_params={"id": "claude"}
        )
        return WaitOutcome(done=False, line=line)
    started = _started_at(ctx)
    last = ctx.state.sessions.last_hook_at
    if last is None or last < started:
        return WaitOutcome(done=False)
    time = last.astimezone(TZ).strftime("%H:%M:%S")
    return WaitOutcome(
        done=True, line=Check(HOOKS_NAME, True, "claude.check.first_event", {"time": time})
    )


CLAUDE_SETUP = SetupSpec(
    steps=(
        CheckStep("check", check),
        ActionStep("hooks", install_hooks),
        WaitStep("first_event", first_event),
    )
)
