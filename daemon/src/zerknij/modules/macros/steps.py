"""Macro steps (spec §10.1) and the built-in `branch.*` macros (§10.3).

A step executor gets a step from the config and a `StepContext`, and returns `True` when the step
was skipped (e.g. the program is already running). It reports an error through `ActionError` with a
message only from constants. `step_executors` at the end of the file has an executor only for the
kinds whose service or platform capability is there; a step without one fails at run time
("krok niedostępny").
"""

import asyncio
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog

from zerknij.contracts.browser import BrowserTabs
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.hubs.base import ExtensionError, to_action_error
from zerknij.modules.macros.config import (
    ActionStep,
    BrowserTabsStep,
    LaunchStep,
    MacroStep,
    TabGroupStep,
    TerminalStep,
    TerminalTab,
    WaitStep,
)
from zerknij.modules.macros.look import BUILTIN_LOOKS
from zerknij.modules.macros.model import ErrorBody, MacroOutcome, MacroResult, StepResult
from zerknij.platform.launcher import AppLauncher, LaunchError, ProcessCheckError
from zerknij.platform.terminal import Terminal, TerminalTabSpec

log = structlog.get_logger(__name__)

LOCKED_MESSAGE = "Komputer jest zablokowany"


@dataclass(frozen=True)
class StepContext:
    macro_id: str
    index: int
    active: Callable[[], bool]


StepExecutor = Callable[[Any, StepContext], Awaitable[bool]]


def action_executor(registry: ActionRegistry) -> StepExecutor:
    """`action` step: an action from the registry; its result does not go into the macro result."""

    async def execute(step: ActionStep, ctx: StepContext) -> bool:
        await registry.invoke(step.name, dict(step.params), active=ctx.active())
        return False

    return execute


async def wait_executor(step: WaitStep, ctx: StepContext) -> bool:
    await asyncio.sleep(step.seconds)
    return False


class StepsMacro:
    """A macro from a list of steps: one by one, each under its own time limit (spec §10.1)."""

    def __init__(
        self,
        macro_id: str,
        label: str,
        steps: Sequence[MacroStep],
        executors: Mapping[str, StepExecutor],
        *,
        active: Callable[[], bool],
        icon: str | None = None,
        color: str | None = None,
    ) -> None:
        self.id = macro_id
        self.label = label
        self.icon = icon
        self.color = color
        self._steps = list(steps)
        self._executors = executors
        self._active = active

    async def run(self) -> MacroOutcome:
        results: list[StepResult] = []
        first_error: ErrorBody | None = None
        for index, step in enumerate(self._steps):
            locked = not self._active()
            if locked:
                # Decision 2: outside `active` the macro stops, also with `continue_on_error`.
                error: ErrorBody | None = ErrorBody(code="locked", message=LOCKED_MESSAGE)
                skipped = False
            else:
                skipped, error = await self._run_step(step, index)
            results.append(StepResult(index=index, ok=error is None, skipped=skipped, error=error))
            if error is None:
                continue
            log.warning(
                "macro_step_failed", macro=self.id, index=index, kind=step.KIND, code=error.code
            )
            if first_error is None:
                first_error = error
            if locked or not step.continue_on_error:
                break
        ok = first_error is None
        result = MacroResult(ok=ok, steps=results).model_dump(mode="json")
        return MacroOutcome(ok=ok, result=result, error=first_error)

    async def _run_step(self, step: MacroStep, index: int) -> tuple[bool, ErrorBody | None]:
        kind = step.KIND
        executor = self._executors.get(kind)
        if executor is None:
            return False, ErrorBody(code="failed", message=f"{kind}: krok niedostępny")
        limit = step.effective_timeout_s
        ctx = StepContext(macro_id=self.id, index=index, active=self._active)
        timeout = asyncio.timeout(limit)
        try:
            async with timeout:
                skipped = await executor(step, ctx)
        except ActionError as exc:
            return False, ErrorBody(code=exc.code, message=exc.message)
        except asyncio.CancelledError as exc:
            current = asyncio.current_task()
            if current is not None and current.cancelling() > 0:
                raise  # cancellation of the macro task (`close()`), not a step error
            # The executor got a CancelledError from someone else's cancelled future: a plain step
            # error.
            return False, self._crashed(kind, index, exc)
        except TimeoutError as exc:
            if timeout.expired():
                return False, ErrorBody(code="timeout", message=f"{kind}: przekroczono {limit:g} s")
            return False, self._crashed(kind, index, exc)
        except Exception as exc:
            return False, self._crashed(kind, index, exc)
        return bool(skipped), None

    def _crashed(self, kind: str, index: int, exc: BaseException) -> ErrorBody:
        # Traceback only to the log; the result and `health` get the class name (spec §11, §12).
        log.exception("macro_step_crashed", macro=self.id, index=index, kind=kind)
        return ErrorBody(
            code="failed", message=f"{kind}: nieoczekiwany błąd ({type(exc).__name__})"
        )


# Without a "PR z gałęzi" macro (user decision 2026-10-06); the `branch.open_pr` action stays.
BRANCH_MACRO_LABELS: dict[str, str] = {
    "branch.open_ticket": "Ticket z gałęzi",
}


def branch_macros(
    actions: Collection[str],
    executors: Mapping[str, StepExecutor],
    *,
    active: Callable[[], bool],
) -> list[StepsMacro]:
    """`branch.*` macros (spec §10.3): one per registered `branch.*` action in `actions`
    (`BranchInfo.branch_actions()`: Jira, Bitbucket).
    """
    return [
        StepsMacro(
            macro_id,
            label,
            [ActionStep(name=macro_id)],
            executors,
            active=active,
            icon=BUILTIN_LOOKS[macro_id][0],
            color=BUILTIN_LOOKS[macro_id][1],
        )
        for macro_id, label in BRANCH_MACRO_LABELS.items()
        if macro_id in actions
    ]


SETTINGS_MACRO_ID = "settings.open"
SETTINGS_MACRO_LABEL = "Ustawienia daemona"


def settings_macro(
    executors: Mapping[str, StepExecutor], *, active: Callable[[], bool]
) -> StepsMacro:
    """The settings panel in the browser: the core's `settings.open` action as the only step
    (always registered; it answers `unavailable` where the panel cannot open)."""
    return StepsMacro(
        SETTINGS_MACRO_ID,
        SETTINGS_MACRO_LABEL,
        [ActionStep(name=SETTINGS_MACRO_ID)],
        executors,
        active=active,
        icon=BUILTIN_LOOKS[SETTINGS_MACRO_ID][0],
        color=BUILTIN_LOOKS[SETTINGS_MACRO_ID][1],
    )


def launch_executor(launcher: AppLauncher) -> StepExecutor:
    """`launch` step: a program through the `AppLauncher` (login shell, decision 3),
    `skip_if_running`.
    """

    async def execute(step: LaunchStep, ctx: StepContext) -> bool:
        try:
            if step.skip_if_running is not None and await launcher.is_running(step.skip_if_running):
                return True
            # Method from the object on every call: tests replace it on `Daemon.platform.launcher`.
            await launcher.launch(step.argv, env=step.env or None, login_shell=True)
        except LaunchError as exc:
            raise ActionError("failed", str(exc)) from exc
        except ProcessCheckError as exc:
            raise ActionError("failed", exc.message) from exc
        return False

    return execute


def tab_group_executor(hub: BrowserTabs) -> StepExecutor:
    """`browser.tab_group` step: an idempotent tab group from M4 (without the extension it starts
    Chrome).
    """

    async def execute(step: TabGroupStep, ctx: StepContext) -> bool:
        try:
            await hub.tab_group(step.title, step.color, step.urls)
        except ExtensionError as exc:
            raise to_action_error(exc) from exc
        except LaunchError as exc:
            raise ActionError("failed", str(exc)) from exc
        return False

    return execute


def browser_tabs_executor(hub: BrowserTabs) -> StepExecutor:
    """`browser.tabs` step: tabs without a group, no duplicates (without the extension it starts
    Chrome).
    """

    async def execute(step: BrowserTabsStep, ctx: StepContext) -> bool:
        try:
            await hub.open_tabs([tab.model_dump(exclude_none=True) for tab in step.tabs])
        except ExtensionError as exc:
            raise to_action_error(exc) from exc
        except LaunchError as exc:
            raise ActionError("failed", str(exc)) from exc
        return False

    return execute


# --- `terminal` step (task 6) ---

# Decision 8: after launching, the step waits until the shells of the new tabs show markers in
# `/proc`, at most that long and no longer than half the step limit. Read at call time (tests).
TERMINAL_CONFIRM_S = 5.0
TERMINAL_POLL_S = 0.1


def tab_marker(macro_id: str, step_index: int, tab_index: int) -> str:
    """Marker of one tab of a `terminal` step: `<macro>/<step>/<tab>`."""
    return f"{macro_id}/{step_index}/{tab_index}"


def _missing_dirs(tabs: Sequence[TerminalTab]) -> list[Path]:
    return [tab.cwd for tab in tabs if not tab.cwd.is_dir()]


async def _confirm_tabs(
    terminal: Terminal, markers: set[str], prefix: str, limit_s: float
) -> set[str]:
    """Waits up to `limit_s` until all `markers` appear in the terminal; returns the missing ones.

    A search error (`OSError`) propagates; so do cancellation and the step limit.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit_s
    while True:
        missing = markers - await asyncio.to_thread(terminal.running_markers, prefix)
        remaining = deadline - loop.time()
        if not missing or remaining <= 0:
            return missing
        await asyncio.sleep(min(TERMINAL_POLL_S, remaining))


def terminal_executor(terminal: Terminal) -> StepExecutor:
    """`terminal` step: a new window only with the tabs whose markers are missing (decision 1).

    When all tabs of the step are alive, the step is skipped. After launching, the step waits for
    the markers of the new tabs (decision 8), so that a macro repeated right away does not duplicate
    them. The log has only tab counts.
    """

    async def execute(step: TerminalStep, ctx: StepContext) -> bool:
        missing_dirs = await asyncio.to_thread(_missing_dirs, step.tabs)
        if missing_dirs:
            raise ActionError("failed", f"terminal: brak katalogu {missing_dirs[0]}")
        prefix = f"{ctx.macro_id}/{ctx.index}/"
        tabs = [
            (
                TerminalTabSpec(cwd=tab.cwd, command=tab.command),
                tab_marker(ctx.macro_id, ctx.index, position),
            )
            for position, tab in enumerate(step.tabs)
        ]
        present = await asyncio.to_thread(terminal.running_markers, prefix)
        missing = [(tab, marker) for tab, marker in tabs if marker not in present]
        log.info(
            "terminal_tabs",
            macro=ctx.macro_id,
            index=ctx.index,
            tabs=len(tabs),
            missing=len(missing),
        )
        if not missing:
            return True
        try:
            await terminal.open_tabs(missing)
        except LaunchError as exc:
            raise ActionError("failed", str(exc)) from exc
        limit = min(TERMINAL_CONFIRM_S, step.effective_timeout_s / 2)
        try:
            unconfirmed = await _confirm_tabs(
                terminal, {marker for _, marker in missing}, prefix, limit
            )
        except OSError as exc:
            log.warning(
                "terminal_tabs_check_failed",
                macro=ctx.macro_id,
                index=ctx.index,
                error=type(exc).__name__,
            )
            return False
        if unconfirmed:
            log.warning(
                "terminal_tabs_unconfirmed",
                macro=ctx.macro_id,
                index=ctx.index,
                missing=len(unconfirmed),
            )
        return False

    return execute


def step_executors(
    registry: ActionRegistry,
    *,
    launcher: AppLauncher | None,
    terminal: Terminal | None,
    tabs: BrowserTabs | None,
) -> dict[str, StepExecutor]:
    """Executors by step kind: `action` and `wait` always, the rest only with what they use."""
    executors: dict[str, StepExecutor] = {
        "action": action_executor(registry),
        "wait": wait_executor,
    }
    if launcher is not None:
        executors["launch"] = launch_executor(launcher)
    if tabs is not None:
        executors["browser.tab_group"] = tab_group_executor(tabs)
        executors["browser.tabs"] = browser_tabs_executor(tabs)
    if terminal is not None:
        executors["terminal"] = terminal_executor(terminal)
    return executors
