"""Action `macro.run` (spec §9, §10.1): parameters, lock, own timeout."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest

from tests.helpers.clock import FakeClock
from tests.helpers.wait import wait_until
from zerknij.core import actions as core_actions
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.events import EventBus
from zerknij.modules.macros import actions as macro_actions
from zerknij.modules.macros.actions import (
    MACRO_ACTION_TIMEOUT_S,
    MacroRunParams,
    register_macro_actions,
)
from zerknij.modules.macros.config import ActionStep, MacroStep, WaitStep
from zerknij.modules.macros.engine import MacroEngine
from zerknij.modules.macros.model import MacrosData
from zerknij.modules.macros.steps import StepExecutor, StepsMacro, action_executor, wait_executor


class Env:
    def __init__(self) -> None:
        clock = FakeClock()
        self.published: list[MacrosData] = []
        self.registry = ActionRegistry()
        self.engine = MacroEngine(
            publish=self.published.append, events=EventBus(clock), clock=clock, initial=lambda: None
        )
        self.executors: dict[str, StepExecutor] = {
            "action": action_executor(self.registry),
            "wait": wait_executor,
        }

    def add(self, macro_id: str, steps: list[MacroStep]) -> None:
        self.engine.add(StepsMacro(macro_id, macro_id, steps, self.executors, active=lambda: True))

    def last_run_ok(self, macro_id: str) -> bool | None:
        (info,) = [m for m in self.published[-1].macros if m.id == macro_id]
        return None if info.last_run is None else info.last_run.ok


@pytest.fixture
async def env() -> AsyncIterator[Env]:
    env = Env()
    env.add("startup", [WaitStep(seconds=0.01)])
    yield env
    await env.engine.close()


def started(env: Env) -> Env:
    register_macro_actions(env.registry, env.engine)
    env.engine.start()
    return env


async def invoke_error(env: Env, params: dict[str, Any], *, active: bool = True) -> ActionError:
    with pytest.raises(ActionError) as info:
        await env.registry.invoke("macro.run", params, active=active)
    return info.value


async def test_macro_run_returns_macro_result(env: Env) -> None:
    started(env)
    result = await env.registry.invoke("macro.run", {"id": "startup"}, active=True)
    assert result == {
        "ok": True,
        "steps": [{"index": 0, "ok": True, "skipped": False, "error": None}],
    }


@pytest.mark.parametrize("params", [{"id": "Zły Id"}, {}, {"id": "x", "y": 1}, {"id": "a" * 65}])
async def test_macro_run_rejects_bad_params(env: Env, params: dict[str, Any]) -> None:
    started(env)
    assert (await invoke_error(env, params)).code == "invalid_params"


def test_params_model_accepts_macro_ids() -> None:
    assert MacroRunParams(id="branch.open_pr").id == "branch.open_pr"
    assert MacroRunParams(id="a" * 64).id == "a" * 64


async def test_macro_run_locked(env: Env) -> None:
    started(env)
    assert (await invoke_error(env, {"id": "startup"}, active=False)).code == "locked"
    assert env.last_run_ok("startup") is None


async def test_macro_run_unknown_and_busy(env: Env) -> None:
    env.add("slow", [WaitStep(seconds=10)])
    started(env)
    assert (await invoke_error(env, {"id": "nope"})).code == "not_found"
    caller = asyncio.create_task(env.registry.invoke("macro.run", {"id": "slow"}, active=True))
    await wait_until(lambda: env.engine.running("slow"))
    assert (await invoke_error(env, {"id": "slow"})).code == "busy"
    caller.cancel()


async def test_macro_run_is_not_cut_by_registry_default_timeout(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Plan scenario only: the default `timeout_s` in `ActionRegistry.register` is bound at
    # definition time, so patching the constant does not change it. The real proof that
    # `macro.run` has its own timeout is `test_macro_run_uses_its_own_timeout`.
    monkeypatch.setattr(core_actions, "ACTION_TIMEOUT_S", 0.1)
    env.add("slow", [WaitStep(seconds=0.3)])
    started(env)
    result = await env.registry.invoke("macro.run", {"id": "slow"}, active=True)
    assert result["ok"] is True


async def test_macro_run_uses_its_own_timeout(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """The action limit is MACRO_ACTION_TIMEOUT_S; after it the macro still runs to completion."""
    assert MACRO_ACTION_TIMEOUT_S == 600.0
    monkeypatch.setattr(macro_actions, "MACRO_ACTION_TIMEOUT_S", 0.05)
    env.add("slow", [WaitStep(seconds=0.2)])
    started(env)
    error = await invoke_error(env, {"id": "slow"})
    assert (error.code, error.message) == ("timeout", "macro.run: przekroczono 0.05 s")
    assert env.engine.running("slow") is True
    await wait_until(lambda: env.last_run_ok("slow") is True)


async def test_action_step_can_run_other_macro_but_not_itself(env: Env) -> None:
    env.add("outer", [ActionStep(name="macro.run", params={"id": "startup"})])
    env.add("self", [ActionStep(name="macro.run", params={"id": "self"})])
    started(env)
    outer = await env.registry.invoke("macro.run", {"id": "outer"}, active=True)
    assert outer["ok"] is True
    assert env.last_run_ok("startup") is True
    own = await env.registry.invoke("macro.run", {"id": "self"}, active=True)
    assert own["steps"] == [
        {
            "index": 0,
            "ok": False,
            "skipped": False,
            "error": {"code": "busy", "message": "Makro self już działa"},
        }
    ]
