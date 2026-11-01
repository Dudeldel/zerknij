"""`StepsMacro`, steps `action` and `wait`, `branch.*` macros (spec §10.1, §10.3)."""

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import structlog
from pydantic import BaseModel, ConfigDict

from zerknij.core.actions import ActionError, ActionRegistry, NoParams
from zerknij.modules.macros.config import (
    ActionStep,
    LaunchStep,
    MacroStep,
    TerminalStep,
    TerminalTab,
    WaitStep,
)
from zerknij.modules.macros.model import ErrorBody, MacroOutcome
from zerknij.modules.macros.steps import (
    BRANCH_MACRO_LABELS,
    LOCKED_MESSAGE,
    StepContext,
    StepExecutor,
    StepsMacro,
    action_executor,
    branch_macros,
    settings_macro,
    step_executors,
    wait_executor,
)
from zerknij.platform.linux.launcher import LinuxLauncher
from zerknij.platform.linux.terminal import LinuxTerminal

pytestmark = pytest.mark.linux_only


def ok_step(index: int, *, skipped: bool = False) -> dict[str, Any]:
    return {"index": index, "ok": True, "skipped": skipped, "error": None}


def failed_step(index: int, code: str, message: str) -> dict[str, Any]:
    return {
        "index": index,
        "ok": False,
        "skipped": False,
        "error": {"code": code, "message": message},
    }


class Recorder:
    """`action` step executor stand-in: records action names, behavior from `script`."""

    def __init__(self, script: dict[str, Callable[[], Any]] | None = None) -> None:
        self.calls: list[str] = []
        self.contexts: list[StepContext] = []
        self._script = script or {}

    async def __call__(self, step: ActionStep, ctx: StepContext) -> bool:
        self.calls.append(step.name)
        self.contexts.append(ctx)
        behaviour = self._script.get(step.name)
        if behaviour is None:
            return False
        return bool(behaviour())


def raise_(exc: Exception) -> Callable[[], Any]:
    def behaviour() -> Any:
        raise exc

    return behaviour


def make_macro(
    steps: list[MacroStep],
    executors: dict[str, StepExecutor],
    *,
    active: Callable[[], bool] = lambda: True,
) -> StepsMacro:
    return StepsMacro("demo", "Demo", steps, executors, active=active)


async def test_two_waits_run_in_order() -> None:
    macro = make_macro([WaitStep(seconds=0.01), WaitStep(seconds=0.01)], {"wait": wait_executor})
    assert (macro.id, macro.label) == ("demo", "Demo")
    outcome = await macro.run()
    assert outcome == MacroOutcome(
        ok=True, result={"ok": True, "steps": [ok_step(0), ok_step(1)]}, error=None
    )


async def test_first_error_stops_macro() -> None:
    recorder = Recorder({"test.a": raise_(ActionError("failed", "x"))})
    macro = make_macro([ActionStep(name="test.a"), ActionStep(name="test.b")], {"action": recorder})
    outcome = await macro.run()
    assert recorder.calls == ["test.a"]
    assert outcome == MacroOutcome(
        ok=False,
        result={"ok": False, "steps": [failed_step(0, "failed", "x")]},
        error=ErrorBody(code="failed", message="x"),
    )


async def test_continue_on_error_runs_next_step_and_keeps_first_error() -> None:
    recorder = Recorder(
        {
            "test.a": raise_(ActionError("failed", "x")),
            "test.b": raise_(ActionError("not_found", "y")),
        }
    )
    macro = make_macro(
        [
            ActionStep(name="test.a", continue_on_error=True),
            ActionStep(name="test.b", continue_on_error=True),
            ActionStep(name="test.c"),
        ],
        {"action": recorder},
    )
    outcome = await macro.run()
    assert recorder.calls == ["test.a", "test.b", "test.c"]
    assert outcome.ok is False
    assert outcome.error == ErrorBody(code="failed", message="x")
    assert outcome.result == {
        "ok": False,
        "steps": [failed_step(0, "failed", "x"), failed_step(1, "not_found", "y"), ok_step(2)],
    }


async def test_skipped_step_is_ok() -> None:
    macro = make_macro([ActionStep(name="test.a")], {"action": Recorder({"test.a": lambda: True})})
    outcome = await macro.run()
    assert outcome.ok is True
    assert outcome.result == {"ok": True, "steps": [ok_step(0, skipped=True)]}


async def test_step_timeout_cancels_executor() -> None:
    cancelled: list[bool] = []

    async def sleepy(_step: WaitStep, _ctx: StepContext) -> bool:
        try:
            await asyncio.sleep(1)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        return False

    macro = make_macro([WaitStep(seconds=0.05, timeout_s=0.1)], {"wait": sleepy})
    loop = asyncio.get_running_loop()
    began = loop.time()
    outcome = await macro.run()
    assert loop.time() - began < 0.5
    assert cancelled == [True]
    assert outcome.result == {
        "ok": False,
        "steps": [failed_step(0, "timeout", "wait: przekroczono 0.1 s")],
    }


async def test_own_timeout_error_of_executor_is_not_step_timeout() -> None:
    async def failing(_step: WaitStep, _ctx: StepContext) -> bool:
        raise TimeoutError

    outcome = await make_macro([WaitStep(seconds=1)], {"wait": failing}).run()
    assert outcome.error == ErrorBody(
        code="failed", message="wait: nieoczekiwany błąd (TimeoutError)"
    )


async def test_cancelled_error_without_macro_cancellation_is_step_error() -> None:
    """The executor waits on a future cancelled by someone else: step error, macro keeps running."""
    foreign: asyncio.Future[None] = asyncio.get_running_loop().create_future()

    async def waiting(_step: ActionStep, _ctx: StepContext) -> bool:
        await foreign
        return False

    macro = make_macro(
        [ActionStep(name="test.a", continue_on_error=True), WaitStep(seconds=0.01)],
        {"action": waiting, "wait": wait_executor},
    )
    task = asyncio.create_task(macro.run())
    await asyncio.sleep(0)
    foreign.cancel()
    outcome = await task
    assert outcome.result == {
        "ok": False,
        "steps": [
            failed_step(0, "failed", "action: nieoczekiwany błąd (CancelledError)"),
            ok_step(1),
        ],
    }


async def test_cancelling_macro_task_propagates() -> None:
    started = asyncio.Event()

    async def waiting(_step: ActionStep, _ctx: StepContext) -> bool:
        started.set()
        await asyncio.sleep(10)
        return False

    task = asyncio.create_task(make_macro([ActionStep(name="test.a")], {"action": waiting}).run())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_lock_before_step_stops_macro_despite_continue_on_error() -> None:
    session = {"active": True}

    def lock() -> bool:
        session["active"] = False
        return False

    recorder = Recorder({"test.a": lock})
    macro = make_macro(
        [
            ActionStep(name="test.a"),
            ActionStep(name="test.b", continue_on_error=True),
            ActionStep(name="test.c", continue_on_error=True),
        ],
        {"action": recorder},
        active=lambda: session["active"],
    )
    outcome = await macro.run()
    assert recorder.calls == ["test.a"]
    assert outcome.ok is False
    assert outcome.error == ErrorBody(code="locked", message=LOCKED_MESSAGE)
    assert outcome.result == {
        "ok": False,
        "steps": [ok_step(0), failed_step(1, "locked", "Komputer jest zablokowany")],
    }


async def test_locked_before_first_step_runs_nothing() -> None:
    recorder = Recorder()
    outcome = await make_macro(
        [ActionStep(name="test.a")], {"action": recorder}, active=lambda: False
    ).run()
    assert recorder.calls == []
    assert outcome.error == ErrorBody(code="locked", message=LOCKED_MESSAGE)


async def test_step_without_executor_fails() -> None:
    outcome = await make_macro([TerminalStep(tabs=[TerminalTab(cwd=Path("/tmp"))])], {}).run()
    assert outcome.result == {
        "ok": False,
        "steps": [failed_step(0, "failed", "terminal: krok niedostępny")],
    }


async def test_unexpected_exception_gives_class_name_only() -> None:
    async def crashing(_step: LaunchStep, _ctx: StepContext) -> bool:
        raise RuntimeError("SEKRET")

    with structlog.testing.capture_logs() as logs:
        outcome = await make_macro([LaunchStep(argv=["x"])], {"launch": crashing}).run()
    assert outcome.result == {
        "ok": False,
        "steps": [failed_step(0, "failed", "launch: nieoczekiwany błąd (RuntimeError)")],
    }
    assert "SEKRET" not in repr(outcome)
    crashed = [entry for entry in logs if entry["event"] == "macro_step_crashed"]
    assert len(crashed) == 1
    failed = [entry for entry in logs if entry["event"] == "macro_step_failed"]
    assert failed == [
        {
            "event": "macro_step_failed",
            "log_level": "warning",
            "macro": "demo",
            "index": 0,
            "kind": "launch",
            "code": "failed",
        }
    ]


async def test_step_failed_log_has_no_message() -> None:
    recorder = Recorder({"test.a": raise_(ActionError("failed", "TREŚĆ"))})
    with structlog.testing.capture_logs() as logs:
        await make_macro([ActionStep(name="test.a")], {"action": recorder}).run()
    assert "TREŚĆ" not in repr(logs)


async def test_executor_gets_context() -> None:
    recorder = Recorder()
    active = lambda: True  # noqa: E731
    macro = StepsMacro(
        "demo",
        "Demo",
        [WaitStep(seconds=0.01), ActionStep(name="test.a")],
        {"wait": wait_executor, "action": recorder},
        active=active,
    )
    await macro.run()
    assert recorder.contexts == [StepContext(macro_id="demo", index=1, active=active)]


# --- action_executor ---


class EchoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    items: list[int]


@pytest.fixture
def echo_registry() -> tuple[ActionRegistry, list[EchoParams]]:
    received: list[EchoParams] = []

    async def echo(params: EchoParams) -> dict[str, Any]:
        received.append(params)
        return {"text": params.text}

    registry = ActionRegistry()
    registry.register("test.echo", EchoParams, echo)
    return registry, received


def ctx(active: bool = True) -> StepContext:
    return StepContext(macro_id="demo", index=0, active=lambda: active)


async def test_action_step_calls_registry_with_params_unchanged(
    echo_registry: tuple[ActionRegistry, list[EchoParams]],
) -> None:
    registry, received = echo_registry
    step = ActionStep(name="test.echo", params={"text": "hej", "items": [1, 2]})
    assert await action_executor(registry)(step, ctx()) is False
    assert received == [EchoParams(text="hej", items=[1, 2])]
    assert step.params == {"text": "hej", "items": [1, 2]}


async def test_action_step_in_macro_is_ok_without_action_result(
    echo_registry: tuple[ActionRegistry, list[EchoParams]],
) -> None:
    registry, _ = echo_registry
    step = ActionStep(name="test.echo", params={"text": "SEKRET", "items": []})
    outcome = await make_macro([step], {"action": action_executor(registry)}).run()
    assert outcome.result == {"ok": True, "steps": [ok_step(0)]}


async def test_unknown_action_is_step_error(
    echo_registry: tuple[ActionRegistry, list[EchoParams]],
) -> None:
    registry, _ = echo_registry
    with pytest.raises(ActionError) as info:
        await action_executor(registry)(ActionStep(name="test.nope"), ctx())
    assert info.value.code == "unknown_action"
    outcome = await make_macro(
        [ActionStep(name="test.nope")], {"action": action_executor(registry)}
    ).run()
    assert outcome.result == {
        "ok": False,
        "steps": [failed_step(0, "unknown_action", "Nieznana akcja: test.nope")],
    }


async def test_action_step_passes_session_state_to_registry(
    echo_registry: tuple[ActionRegistry, list[EchoParams]],
) -> None:
    registry, received = echo_registry
    step = ActionStep(name="test.echo", params={"text": "hej", "items": []})
    with pytest.raises(ActionError) as info:
        await action_executor(registry)(step, ctx(active=False))
    assert info.value.code == "locked"
    assert received == []


# --- wait_executor ---


async def test_wait_executor_sleeps() -> None:
    loop = asyncio.get_running_loop()
    began = loop.time()
    assert await wait_executor(WaitStep(seconds=0.05), ctx()) is False
    assert loop.time() - began >= 0.05


# --- branch_macros ---


def branch_registry(*names: str) -> tuple[ActionRegistry, list[str]]:
    calls: list[str] = []
    registry = ActionRegistry()
    for name in names:

        async def handler(_params: NoParams, name: str = name) -> dict[str, Any]:
            calls.append(name)
            return {}

        registry.register(name, NoParams, handler)
    return registry, calls


def test_branch_macros_follow_registered_actions() -> None:
    # `actions` is what the Atlassian module registered (`BranchInfo.branch_actions()`).
    registry, _ = branch_registry("branch.open_ticket", "branch.open_pr", "jira.open")
    macros = branch_macros(registry.names(), {}, active=lambda: True)
    assert [(macro.id, macro.label) for macro in macros] == [
        ("branch.open_ticket", "Ticket z gałęzi"),
    ]
    assert BRANCH_MACRO_LABELS == {"branch.open_ticket": "Ticket z gałęzi"}


def test_branch_macro_has_builtin_look() -> None:
    registry, _ = branch_registry("branch.open_ticket")
    (macro,) = branch_macros(registry.names(), {}, active=lambda: True)
    assert (macro.icon, macro.color) == ("confirmation_number", "blue")


def test_steps_macro_passes_icon_and_color() -> None:
    macro = StepsMacro("demo", "Demo", [], {}, active=lambda: True, icon="bolt", color="red")
    assert (macro.icon, macro.color) == ("bolt", "red")
    plain = make_macro([], {})
    assert (plain.icon, plain.color) == (None, None)


def test_branch_macros_without_actions() -> None:
    registry, _ = branch_registry("jira.open")
    assert branch_macros(registry.names(), {}, active=lambda: True) == []


def test_branch_open_pr_has_no_macro() -> None:
    # User decision 2026-10-06: no "PR z gałęzi" macro; the branch.open_pr action stays.
    registry, _ = branch_registry("branch.open_pr")
    assert branch_macros(registry.names(), {}, active=lambda: True) == []


async def test_branch_open_ticket_macro_calls_its_action_as_only_step() -> None:
    registry, calls = branch_registry("branch.open_ticket", "branch.open_pr")
    executors: dict[str, StepExecutor] = {"action": action_executor(registry)}
    (open_ticket,) = branch_macros(registry.names(), executors, active=lambda: True)
    outcome = await open_ticket.run()
    assert calls == ["branch.open_ticket"]
    assert outcome.result == {"ok": True, "steps": [ok_step(0)]}


async def test_settings_macro_calls_the_settings_action() -> None:
    registry, calls = branch_registry("settings.open")
    executors: dict[str, StepExecutor] = {"action": action_executor(registry)}
    macro = settings_macro(executors, active=lambda: True)
    assert (macro.id, macro.label) == ("settings.open", "Ustawienia daemona")
    outcome = await macro.run()
    assert calls == ["settings.open"]
    assert outcome.result == {"ok": True, "steps": [ok_step(0)]}


async def test_branch_macro_respects_lock() -> None:
    registry, calls = branch_registry("branch.open_ticket")
    executors: dict[str, StepExecutor] = {"action": action_executor(registry)}
    (open_ticket,) = branch_macros(registry.names(), executors, active=lambda: False)
    outcome = await open_ticket.run()
    assert calls == []
    assert outcome.error == ErrorBody(code="locked", message=LOCKED_MESSAGE)


class NoTabs:
    async def tab_group(self, title: str, color: str, urls: Any) -> dict[str, Any]:
        return {}

    async def open_tabs(self, tabs: Any) -> dict[str, Any]:
        return {}


def test_step_executors_only_for_what_is_there() -> None:
    registry = ActionRegistry()
    bare = step_executors(registry, launcher=None, terminal=None, tabs=None)
    assert list(bare) == ["action", "wait"]
    assert bare["wait"] is wait_executor
    launcher = LinuxLauncher()
    full = step_executors(
        registry, launcher=launcher, terminal=LinuxTerminal(launcher), tabs=NoTabs()
    )
    assert list(full) == [
        "action",
        "wait",
        "launch",
        "browser.tab_group",
        "browser.tabs",
        "terminal",
    ]
    without_browser = step_executors(
        registry, launcher=launcher, terminal=LinuxTerminal(launcher), tabs=None
    )
    assert list(without_browser) == ["action", "wait", "launch", "terminal"]
