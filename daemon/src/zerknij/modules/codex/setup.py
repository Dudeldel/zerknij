"""The settings panel's Codex wizard (plan S19): the command, a check of the program and the plan
limits, the hooks installed as `zerknij codex-hooks install` does, the user's trust in Codex's
`/hooks`, a wait until Codex reports them trusted, and a save.

The module is off by default, so it usually does not run while the wizard does (`ctx.state` is
None): every handler works from the drafted section, the paths and the daemon's address. The
wizard starts with the command because the check runs it, and the service's `PATH` may lack nvm's
`node`; it ends with a save, which turns the module on.
"""

import asyncio
import dataclasses

from zerknij import paths
from zerknij.core.checks import Check
from zerknij.core.setup import (
    ActionStep,
    CheckStep,
    FormStep,
    InfoStep,
    SaveStep,
    SetupContext,
    SetupSpec,
    StepOutcome,
    WaitOutcome,
    WaitStep,
)
from zerknij.modules.codex import hooks
from zerknij.modules.codex.checks import (
    check_codex_hook_trust,
    check_codex_program,
    check_codex_usage,
)
from zerknij.modules.codex.config import CodexConfig

__all__ = ["CODEX_SETUP", "TRUST_TIMEOUT_S", "check", "install_hooks", "trusted"]

HOOKS_NAME = "codex.check_name.hooks"
# The app-server's limit in a trust poll: with its cleanup (up to 2 s) it stays under the engine's
# 10 s per poll, so a hanging Codex gives its own line rather than the engine's timeout.
TRUST_TIMEOUT_S = 6.0
# Each poll starts a short-lived app-server.
TRUST_POLL_S = 3.0


def _config(ctx: SetupContext) -> CodexConfig:
    """The drafted section (a ValidationError is the engine's failed line)."""
    return CodexConfig.model_validate(dict(ctx.draft))


async def check(ctx: SetupContext) -> StepOutcome:
    """The `doctor` lines `codex: program` and `codex: limity` with the drafted section.

    The step passes on the program, which the trust wait needs too; the limits line says what is
    wrong (e.g. not logged in), and the sessions work without the limits.
    """
    config = _config(ctx)
    # At once: up to 10 s each (plus the cleanup) one after the other could overrun the engine's
    # 30 s. Each turns its expected failures into a line.
    program, usage = await asyncio.gather(check_codex_program(config), check_codex_usage(config))
    if not program.ok:
        program = dataclasses.replace(program, hint_code="codex.hint.form")
    return StepOutcome(ok=program.ok, lines=(program, usage))


async def install_hooks(ctx: SetupContext) -> StepOutcome:
    """`zerknij codex-hooks install`: the entries in `hooks.json` of the drafted Codex home and
    the hook script posting to this daemon (`ctx.client_url`), with the lines it prints."""
    hooks_path = hooks.hooks_file(_config(ctx).home())
    # Absolute paths, as the command writes them: Codex runs the hook in the session directory.
    script = paths.codex_hook_script().absolute()
    try:
        # File reads and writes off the daemon's event loop.
        result = await asyncio.to_thread(
            hooks.install,
            hooks_path,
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
        params = {"hooks": str(hooks_path), "events": list(result.added_events)}
        lines.append(Check(HOOKS_NAME, True, "codex.check.hooks_added", params))
    else:
        lines.append(
            Check(HOOKS_NAME, True, "codex.check.hooks_present", {"hooks": str(hooks_path)})
        )
    if result.backup is not None:
        lines.append(
            Check(HOOKS_NAME, True, "codex.check.hooks_backup", {"path": str(result.backup)})
        )
    if result.script_changed:
        lines.append(
            Check(HOOKS_NAME, True, "codex.check.hook_script_written", {"script": str(script)})
        )
    else:
        lines.append(Check(HOOKS_NAME, True, "codex.check.hook_script", {"script": str(script)}))
    # The command's closing note: the trust is the user's, in Codex's `/hooks`.
    lines.append(Check(HOOKS_NAME, True, "codex.check.trust_note"))
    lines.append(Check(HOOKS_NAME, True, "codex.check.trust_note_until"))
    return StepOutcome(ok=True, lines=tuple(lines))


async def trusted(ctx: SetupContext) -> WaitOutcome:
    """Done when the `codex: zaufanie hooków` line of `doctor` is ✔ (Codex's `hooks/list` with
    the drafted section); until then that line says what is missing."""
    line = await check_codex_hook_trust(_config(ctx), timeout_s=TRUST_TIMEOUT_S)
    return WaitOutcome(done=line.ok, line=line)


CODEX_SETUP = SetupSpec(
    steps=(
        FormStep("command", fields=("codex_command",)),
        CheckStep("check", check),
        ActionStep("hooks", install_hooks),
        InfoStep("trust"),
        WaitStep("trusted", trusted, interval_s=TRUST_POLL_S),
        SaveStep("save"),
    )
)
