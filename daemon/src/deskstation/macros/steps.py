"""Kroki makr (spec §10.1) i makra wbudowane `branch.*` (§10.3).

Wykonawca kroku dostaje krok z configu i `StepContext`, a zwraca `True`, gdy krok pominął
(np. program już działa). Błąd zgłasza przez `ActionError` z komunikatem tylko ze stałych.
Zadania 5 i 6 dopisują wykonawców `launch`, `browser.tab_group` i `terminal` na końcu pliku;
`browser.tabs` stoi obok `browser.tab_group`.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog

from deskstation.config import (
    ActionStep,
    BrowserTabsStep,
    LaunchStep,
    MacroStep,
    TabGroupStep,
    TerminalStep,
    TerminalTab,
    WaitStep,
)
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.hubs.base import ExtensionError, to_action_error
from deskstation.hubs.browser import BrowserHub
from deskstation.integrations.launcher import Launcher, LaunchError
from deskstation.integrations.procs import ProcessCheckError, is_running
from deskstation.integrations.terminal import running_markers, tab_marker, terminal_argv
from deskstation.macros.look import BUILTIN_LOOKS
from deskstation.macros.model import ErrorBody, MacroOutcome, MacroResult, StepResult

log = structlog.get_logger(__name__)

LOCKED_MESSAGE = "Komputer jest zablokowany"


@dataclass(frozen=True)
class StepContext:
    macro_id: str
    index: int
    active: Callable[[], bool]


StepExecutor = Callable[[Any, StepContext], Awaitable[bool]]


def action_executor(registry: ActionRegistry) -> StepExecutor:
    """Krok `action`: akcja z rejestru; jej wynik nie trafia do wyniku makra."""

    async def execute(step: ActionStep, ctx: StepContext) -> bool:
        await registry.invoke(step.name, dict(step.params), active=ctx.active())
        return False

    return execute


async def wait_executor(step: WaitStep, ctx: StepContext) -> bool:
    await asyncio.sleep(step.seconds)
    return False


class StepsMacro:
    """Makro z listy kroków: po kolei, każdy pod własnym limitem czasu (spec §10.1)."""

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
        # Bez kopii: zadania 5 i 6 dopisują wykonawców do słownika daemona.
        self._executors = executors
        self._active = active

    async def run(self) -> MacroOutcome:
        results: list[StepResult] = []
        first_error: ErrorBody | None = None
        for index, step in enumerate(self._steps):
            locked = not self._active()
            if locked:
                # Decyzja 2: poza `active` makro staje, także przy `continue_on_error`.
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
                raise  # anulowanie zadania makra (`close()`), nie błąd kroku
            # Wykonawca dostał CancelledError z cudzej anulowanej future: zwykły błąd kroku.
            return False, self._crashed(kind, index, exc)
        except TimeoutError as exc:
            if timeout.expired():
                return False, ErrorBody(code="timeout", message=f"{kind}: przekroczono {limit:g} s")
            return False, self._crashed(kind, index, exc)
        except Exception as exc:
            return False, self._crashed(kind, index, exc)
        return bool(skipped), None

    def _crashed(self, kind: str, index: int, exc: BaseException) -> ErrorBody:
        # Traceback tylko do logu; wynik i `health` dostają nazwę klasy (spec §11, §12).
        log.exception("macro_step_crashed", macro=self.id, index=index, kind=kind)
        return ErrorBody(
            code="failed", message=f"{kind}: nieoczekiwany błąd ({type(exc).__name__})"
        )


# Bez makra „PR z gałęzi” (decyzja użytkownika 2026-10-06); akcja `branch.open_pr` zostaje.
BRANCH_MACRO_LABELS: dict[str, str] = {
    "branch.open_ticket": "Ticket z gałęzi",
}


def branch_macros(
    registry: ActionRegistry,
    executors: Mapping[str, StepExecutor],
    *,
    active: Callable[[], bool],
) -> list[StepsMacro]:
    """Makra `branch.*` (spec §10.3): jedno na akcję obecną w rejestrze (Jira, Bitbucket)."""
    names = set(registry.names())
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
        if macro_id in names
    ]


def launch_executor(launcher: Launcher) -> StepExecutor:
    """Krok `launch`: program przez `Launcher` (powłoka logowania, decyzja 3), `skip_if_running`."""

    async def execute(step: LaunchStep, ctx: StepContext) -> bool:
        try:
            if step.skip_if_running is not None and await is_running(step.skip_if_running):
                return True
            # Metoda z obiektu przy każdym wywołaniu: testy podmieniają ją na `Daemon.launcher`.
            await launcher.launch(step.argv, env=step.env or None, login_shell=True)
        except LaunchError as exc:
            raise ActionError("failed", str(exc)) from exc
        except ProcessCheckError as exc:
            raise ActionError("failed", exc.message) from exc
        return False

    return execute


def tab_group_executor(hub: BrowserHub) -> StepExecutor:
    """Krok `browser.tab_group`: idempotentna grupa kart z M4 (bez rozszerzenia startuje Chrome)."""

    async def execute(step: TabGroupStep, ctx: StepContext) -> bool:
        try:
            await hub.tab_group(step.title, step.color, step.urls)
        except ExtensionError as exc:
            raise to_action_error(exc) from exc
        except LaunchError as exc:
            raise ActionError("failed", str(exc)) from exc
        return False

    return execute


def browser_tabs_executor(hub: BrowserHub) -> StepExecutor:
    """Krok `browser.tabs`: karty bez grupy, bez dublowania (bez rozszerzenia startuje Chrome)."""

    async def execute(step: BrowserTabsStep, ctx: StepContext) -> bool:
        try:
            await hub.open_tabs([tab.model_dump(exclude_none=True) for tab in step.tabs])
        except ExtensionError as exc:
            raise to_action_error(exc) from exc
        except LaunchError as exc:
            raise ActionError("failed", str(exc)) from exc
        return False

    return execute


# --- krok `terminal` (zadanie 6) ---

# Decyzja 8: po uruchomieniu krok czeka, aż powłoki nowych kart pokażą znaczniki w `/proc`,
# najwyżej tyle i nie dłużej niż połowa limitu kroku. Czytane w chwili wywołania (testy).
TERMINAL_CONFIRM_S = 5.0
TERMINAL_POLL_S = 0.1


def _missing_dirs(tabs: Sequence[TerminalTab]) -> list[Path]:
    return [tab.cwd for tab in tabs if not tab.cwd.is_dir()]


async def _confirm_tabs(markers: set[str], prefix: str, limit_s: float) -> set[str]:
    """Czeka do `limit_s`, aż wszystkie `markers` pojawią się w `/proc`; zwraca brakujące.

    Błąd przeszukania (`OSError`) idzie dalej; anulowanie i limit kroku też.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit_s
    while True:
        missing = markers - await asyncio.to_thread(running_markers, prefix)
        remaining = deadline - loop.time()
        if not missing or remaining <= 0:
            return missing
        await asyncio.sleep(min(TERMINAL_POLL_S, remaining))


def terminal_executor(launcher: Launcher) -> StepExecutor:
    """Krok `terminal`: nowe okno tylko z kartami, których znaczników brak (decyzja 1).

    Gdy wszystkie karty kroku żyją, krok jest pominięty. Po uruchomieniu krok czeka na
    znaczniki nowych kart (decyzja 8), żeby powtórzone zaraz makro ich nie zdublowało.
    Log ma tylko liczby kart.
    """

    async def execute(step: TerminalStep, ctx: StepContext) -> bool:
        missing_dirs = await asyncio.to_thread(_missing_dirs, step.tabs)
        if missing_dirs:
            raise ActionError("failed", f"terminal: brak katalogu {missing_dirs[0]}")
        prefix = f"{ctx.macro_id}/{ctx.index}/"
        tabs = [
            (tab, tab_marker(ctx.macro_id, ctx.index, position))
            for position, tab in enumerate(step.tabs)
        ]
        present = await asyncio.to_thread(running_markers, prefix)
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
            await launcher.launch(terminal_argv(missing))
        except LaunchError as exc:
            raise ActionError("failed", str(exc)) from exc
        limit = min(TERMINAL_CONFIRM_S, step.effective_timeout_s / 2)
        try:
            unconfirmed = await _confirm_tabs({marker for _, marker in missing}, prefix, limit)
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
