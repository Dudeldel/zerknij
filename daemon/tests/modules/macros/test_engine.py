"""`MacroEngine` (spec §10.1, §5.4, §5.5): single instance, caller independence, shutdown."""

import asyncio
from collections.abc import Callable, Sequence
from typing import Any

import pytest

from tests.helpers.clock import FakeClock
from tests.helpers.wait import wait_until
from zerknij.catalog import full_catalog
from zerknij.core.actions import ActionError
from zerknij.core.events import Event, EventBus, EventSubscription
from zerknij.core.privacy import PrivacyGate
from zerknij.core.topics import TopicState, TopicStatus
from zerknij.modules.macros import engine as engine_module
from zerknij.modules.macros.config import ActionStep, WaitStep
from zerknij.modules.macros.engine import CLOSE_TIMEOUT_S, TOPIC, MacroEngine
from zerknij.modules.macros.model import ErrorBody, LastRun, MacroOutcome, MacrosData
from zerknij.modules.macros.steps import StepContext, StepsMacro, wait_executor

RESULT: dict[str, Any] = {
    "ok": True,
    "steps": [{"index": 0, "ok": True, "skipped": False, "error": None}],
}
OK = MacroOutcome(ok=True, result=RESULT, error=None)


class FakeMacro:
    """A macro waiting for `release`; counts starts and cancellations."""

    def __init__(
        self,
        macro_id: str,
        label: str = "Etykieta",
        *,
        outcome: MacroOutcome = OK,
        error: BaseException | None = None,
        hold: bool = False,
        stubborn: bool = False,
        icon: str | None = None,
        color: str | None = None,
    ) -> None:
        self.id = macro_id
        self.label = label
        self.icon = icon
        self.color = color
        self.outcome = outcome
        self.error = error
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        if not hold:
            self.release.set()
        self.stubborn = stubborn
        self.cancels = 0
        self.runs = 0

    async def run(self) -> MacroOutcome:
        self.runs += 1
        self.started.set()
        while not self.release.is_set():
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                self.cancels += 1
                if not self.stubborn:
                    raise
        if self.error is not None:
            raise self.error
        return self.outcome


class Env:
    def __init__(
        self,
        initial: Callable[[], dict[str, Any] | None] = lambda: None,
        favorites: Sequence[str] | None = None,
    ) -> None:
        self.clock = FakeClock()
        self.events = EventBus(self.clock)
        self.published: list[MacrosData] = []
        self.engine = MacroEngine(
            publish=self.published.append,
            events=self.events,
            clock=self.clock,
            initial=initial,
            favorites=favorites,
        )
        self.subscription: EventSubscription = self.events.subscribe()

    def info(self, macro_id: str, index: int = -1) -> dict[str, Any]:
        data = self.published[index].model_dump(mode="json")
        (item,) = [entry for entry in data["macros"] if entry["id"] == macro_id]
        return item

    async def next_event(self, timeout: float = 1.0) -> Event:
        return await asyncio.wait_for(self.subscription.next(), timeout)

    async def no_event(self) -> None:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(self.subscription.next(), 0.05)


async def run_error(engine: MacroEngine, macro_id: str) -> ActionError:
    with pytest.raises(ActionError) as info:
        await engine.run(macro_id)
    return info.value


def test_topic_name() -> None:
    assert TOPIC == "macros"
    assert CLOSE_TIMEOUT_S == 1.0


def test_add_keeps_order_and_rejects_duplicates() -> None:
    env = Env()
    env.engine.add(FakeMacro("startup"))
    env.engine.add(FakeMacro("branch.open_pr"))
    with pytest.raises(ValueError):
        env.engine.add(FakeMacro("startup"))
    assert env.engine.ids() == ["startup", "branch.open_pr"]
    assert env.engine.running("startup") is False
    assert env.engine.running("nope") is False


async def test_start_publishes_all_macros_not_running() -> None:
    env = Env()
    env.engine.add(FakeMacro("startup", "Start"))
    env.engine.add(FakeMacro("standup", "Standup"))
    env.engine.start()
    assert env.published[-1].model_dump(mode="json") == {
        "macros": [
            {
                "id": "startup",
                "label": "Start",
                "icon": None,
                "color": None,
                "running": False,
                "last_run": None,
            },
            {
                "id": "standup",
                "label": "Standup",
                "icon": None,
                "color": None,
                "running": False,
                "last_run": None,
            },
        ],
        "favorites": ["startup", "standup"],
    }


def five_macros(env: Env) -> None:
    for macro_id in ("a", "b", "c", "d", "e"):
        env.engine.add(FakeMacro(macro_id))


def test_favorites_default_to_first_three() -> None:
    env = Env()
    five_macros(env)
    assert env.engine.favorites() == ["a", "b", "c"]


def test_favorites_follow_configured_list_order() -> None:
    env = Env(favorites=["c", "a"])
    five_macros(env)
    assert env.engine.favorites() == ["c", "a"]


def test_favorites_skip_ids_missing_in_engine() -> None:
    env = Env(favorites=["x", "a"])
    five_macros(env)
    assert env.engine.favorites() == ["a"]


def test_favorites_explicit_empty_list_stays_empty() -> None:
    env = Env(favorites=[])
    five_macros(env)
    assert env.engine.favorites() == []


def test_published_data_carries_favorites_icon_and_color() -> None:
    env = Env(favorites=["lock"])
    env.engine.add(FakeMacro("lock", icon="lock", color=None))
    env.engine.add(FakeMacro("other", icon="bolt", color="red"))
    env.engine.start()
    data = env.published[-1].model_dump(mode="json")
    assert data["favorites"] == ["lock"]
    assert [(m["icon"], m["color"]) for m in data["macros"]] == [("lock", None), ("bolt", "red")]


async def test_every_publication_carries_favorites_icon_and_color() -> None:
    env = Env(favorites=["lock"])
    env.engine.add(FakeMacro("lock", icon="lock"))
    env.engine.start()
    await env.engine.run("lock")
    assert len(env.published) == 3
    for data in env.published:
        assert data.favorites == ["lock"]
        assert data.macros[0].icon == "lock"
        assert data.macros[0].color is None


async def test_run_returns_result_and_publishes_running_then_last_run() -> None:
    env = Env()
    env.engine.add(FakeMacro("startup"))
    env.engine.start()
    assert await env.engine.run("startup") == RESULT
    assert len(env.published) == 3
    assert env.info("startup", 1)["running"] is True
    assert env.info("startup", 1)["last_run"] is None
    finished = env.published[2].macros[0]
    assert finished.running is False
    assert finished.last_run == LastRun(at=env.clock.now(), ok=True, error=None)
    event = await env.next_event()
    assert event.kind == "macro.finished"
    assert event.data == {"id": "startup", "ok": True, "result": RESULT}


async def test_running_is_published_before_macro_finishes() -> None:
    env = Env()
    macro = FakeMacro("startup", hold=True)
    env.engine.add(macro)
    env.engine.start()
    caller = asyncio.create_task(env.engine.run("startup"))
    await macro.started.wait()
    assert env.engine.running("startup") is True
    assert env.info("startup")["running"] is True
    macro.release.set()
    assert await caller == RESULT
    assert env.engine.running("startup") is False


async def test_second_run_of_same_macro_is_busy_others_run() -> None:
    env = Env()
    slow = FakeMacro("startup", hold=True)
    env.engine.add(slow)
    env.engine.add(FakeMacro("other"))
    env.engine.start()
    caller = asyncio.create_task(env.engine.run("startup"))
    await slow.started.wait()
    error = await run_error(env.engine, "startup")
    assert (error.code, error.message) == ("busy", "Makro startup już działa")
    assert await env.engine.run("other") == RESULT
    slow.release.set()
    assert await caller == RESULT
    assert slow.runs == 1
    # After it finishes, it is allowed again.
    assert await env.engine.run("startup") == RESULT


async def test_unknown_macro_is_not_found() -> None:
    env = Env()
    env.engine.start()
    error = await run_error(env.engine, "nope")
    assert (error.code, error.message) == ("not_found", "Nieznane makro: nope")


async def test_cancelled_caller_does_not_stop_macro() -> None:
    env = Env()
    macro = FakeMacro("startup", hold=True)
    env.engine.add(macro)
    env.engine.start()
    caller = asyncio.create_task(env.engine.run("startup"))
    await macro.started.wait()
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    assert macro.cancels == 0
    assert env.engine.running("startup") is True
    macro.release.set()
    event = await env.next_event()
    assert event.data == {"id": "startup", "ok": True, "result": RESULT}
    assert env.published[-1].macros[0].last_run == LastRun(at=env.clock.now(), ok=True, error=None)
    assert env.engine.running("startup") is False


async def test_close_cancels_running_macro_without_finish() -> None:
    env = Env()
    env.engine.add(
        StepsMacro(
            "slow", "Wolne", [WaitStep(seconds=10)], {"wait": wait_executor}, active=lambda: True
        )
    )
    env.engine.start()
    caller = asyncio.create_task(env.engine.run("slow"))
    await asyncio.sleep(0.01)
    assert env.engine.running("slow") is True
    published = len(env.published)
    loop = asyncio.get_running_loop()
    began = loop.time()
    await env.engine.close()
    assert loop.time() - began <= CLOSE_TIMEOUT_S + 0.5
    # The caller gets an action error instead of a cancellation.
    with pytest.raises(ActionError) as info:
        await caller
    assert (info.value.code, info.value.message) == ("unavailable", "Daemon kończy pracę")
    await env.no_event()
    assert len(env.published) == published
    error = await run_error(env.engine, "slow")
    assert (error.code, error.message) == ("unavailable", "Daemon kończy pracę")


async def test_close_without_macros_is_immediate() -> None:
    env = Env()
    env.engine.add(FakeMacro("startup"))
    env.engine.start()
    await env.engine.close()
    assert (await run_error(env.engine, "startup")).code == "unavailable"
    assert (await run_error(env.engine, "nope")).code == "unavailable"


async def test_close_waits_at_most_close_timeout_for_stubborn_macro(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(engine_module, "CLOSE_TIMEOUT_S", 0.05)
    env = Env()
    macro = FakeMacro("startup", hold=True, stubborn=True)
    env.engine.add(macro)
    env.engine.start()
    caller = asyncio.create_task(env.engine.run("startup"))
    await macro.started.wait()
    published = len(env.published)
    loop = asyncio.get_running_loop()
    began = loop.time()
    await env.engine.close()
    assert loop.time() - began < 0.5
    assert macro.cancels == 1
    # A macro that outlived shutdown neither publishes nor emits.
    macro.release.set()
    await caller
    await env.no_event()
    assert len(env.published) == published


async def test_caller_cancelled_while_closing_gets_cancelled_error() -> None:
    """Shutdown plus caller cancellation: the caller gets the cancellation, not `unavailable`."""
    env = Env()
    macro = FakeMacro("startup", hold=True)
    env.engine.add(macro)
    env.engine.start()
    caller = asyncio.create_task(env.engine.run("startup"))
    await macro.started.wait()
    inner = env.engine._tasks["startup"]
    closing = asyncio.create_task(env.engine.close())
    # The test wakes up after the macro ends before the caller wakes (the `shield` callback
    # registered earlier schedules the caller only in its own pass).
    with pytest.raises(asyncio.CancelledError):
        await inner
    assert inner.cancelled()
    assert not caller.done()
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    await closing


async def test_macro_task_cancelled_without_close_is_not_unavailable() -> None:
    """`unavailable` only on shutdown; other cancellation of the macro task passes to the caller."""
    env = Env()
    macro = FakeMacro("startup", hold=True)
    env.engine.add(macro)
    env.engine.start()
    caller = asyncio.create_task(env.engine.run("startup"))
    await macro.started.wait()
    env.engine._tasks["startup"].cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    assert env.engine.running("startup") is False


async def test_cancelled_error_from_foreign_future_finishes_macro_normally() -> None:
    env = Env()
    foreign: asyncio.Future[None] = asyncio.get_running_loop().create_future()

    async def waiting(_step: ActionStep, _ctx: StepContext) -> bool:
        await foreign
        return False

    env.engine.add(
        StepsMacro(
            "startup",
            "Start",
            [ActionStep(name="test.a")],
            {"action": waiting},
            active=lambda: True,
        )
    )
    env.engine.start()
    caller = asyncio.create_task(env.engine.run("startup"))
    await wait_until(lambda: env.engine.running("startup"))
    await asyncio.sleep(0)
    foreign.cancel()
    error = ErrorBody(code="failed", message="action: nieoczekiwany błąd (CancelledError)")
    result = {
        "ok": False,
        "steps": [{"index": 0, "ok": False, "skipped": False, "error": error.model_dump()}],
    }
    assert await caller == result
    event = await env.next_event()
    assert event.data == {"id": "startup", "ok": False, "result": result}
    finished = env.published[-1].macros[0]
    assert finished.running is False
    assert finished.last_run == LastRun(at=env.clock.now(), ok=False, error=error)
    assert env.engine.running("startup") is False


async def test_cancelled_error_from_macro_itself_is_failed_not_unavailable() -> None:
    env = Env()
    env.engine.add(FakeMacro("boom", error=asyncio.CancelledError()))
    env.engine.start()
    error = await run_error(env.engine, "boom")
    assert (error.code, error.message) == ("failed", "boom: nieoczekiwany błąd (CancelledError)")
    event = await env.next_event()
    assert event.data == {"id": "boom", "ok": False, "result": None}
    assert env.engine.running("boom") is False


async def test_start_restores_last_run_of_known_macros() -> None:
    last_run = {
        "at": "2026-10-04T08:00:00+02:00",
        "ok": False,
        "error": {"code": "failed", "message": "launch: krok niedostępny"},
    }
    initial = {
        "macros": [
            {"id": "startup", "label": "Stara", "running": True, "last_run": last_run},
            {"id": "gone", "label": "Usunięte", "running": False, "last_run": last_run},
            {"id": "standup", "label": "Standup", "running": False, "last_run": "zły"},
        ]
    }
    env = Env(lambda: initial)
    env.engine.add(FakeMacro("startup", "Start"))
    env.engine.add(FakeMacro("standup", "Standup"))
    env.engine.start()
    assert env.published[-1].model_dump(mode="json") == {
        "macros": [
            {
                "id": "startup",
                "label": "Start",
                "icon": None,
                "color": None,
                "running": False,
                "last_run": {
                    "at": "2026-10-04T08:00:00+02:00",
                    "ok": False,
                    "error": {"code": "failed", "message": "launch: krok niedostępny"},
                },
            },
            {
                "id": "standup",
                "label": "Standup",
                "icon": None,
                "color": None,
                "running": False,
                "last_run": None,
            },
        ],
        "favorites": ["startup", "standup"],
    }


@pytest.mark.parametrize(
    "initial",
    [
        None,
        {},
        {"macros": "zły"},
        {"macros": ["zły", 1, None, {"id": ["lista"]}, {"id": "startup"}]},
        {"macros": [{"id": "startup", "last_run": {"at": "zły", "ok": True, "error": None}}]},
    ],
)
async def test_start_ignores_broken_initial_data(initial: dict[str, Any] | None) -> None:
    env = Env(lambda: initial)
    env.engine.add(FakeMacro("startup", "Start"))
    env.engine.start()
    assert env.info("startup") == {
        "id": "startup",
        "label": "Start",
        "icon": None,
        "color": None,
        "running": False,
        "last_run": None,
    }


async def test_crashing_macro_gives_failed_error() -> None:
    env = Env()
    env.engine.add(FakeMacro("boom", error=ValueError("SEKRET")))
    env.engine.start()
    error = await run_error(env.engine, "boom")
    assert (error.code, error.message) == ("failed", "boom: nieoczekiwany błąd (ValueError)")
    event = await env.next_event()
    assert event.data == {"id": "boom", "ok": False, "result": None}
    assert env.published[-1].macros[0].last_run == LastRun(
        at=env.clock.now(),
        ok=False,
        error=ErrorBody(code="failed", message="boom: nieoczekiwany błąd (ValueError)"),
    )
    assert env.engine.running("boom") is False
    assert "SEKRET" not in repr(env.published)


async def test_outcome_without_result_raises_its_error() -> None:
    env = Env()
    outcome = MacroOutcome(ok=False, result=None, error=ErrorBody(code="locked", message="m"))
    env.engine.add(FakeMacro("startup", outcome=outcome))
    env.engine.start()
    error = await run_error(env.engine, "startup")
    assert (error.code, error.message) == ("locked", "m")


async def test_failed_macro_result_is_returned_not_raised() -> None:
    env = Env()
    result = {"ok": False, "steps": []}
    error = ErrorBody(code="timeout", message="wait: przekroczono 1 s")
    env.engine.add(FakeMacro("startup", outcome=MacroOutcome(ok=False, result=result, error=error)))
    env.engine.start()
    assert await env.engine.run("startup") == result
    assert env.published[-1].macros[0].last_run == LastRun(
        at=env.clock.now(), ok=False, error=error
    )


async def test_finished_event_carries_run_result_and_is_cut_when_locked() -> None:
    env = Env()
    env.engine.add(FakeMacro("startup"))
    env.engine.start()
    result = await env.engine.run("startup")
    event = await env.next_event()
    assert set(event.data) == {"id", "ok", "result"}
    assert event.data["result"] == result
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_event(
        event, active=False
    )
    assert projected.data == {"id": "startup", "ok": True}


async def test_macros_topic_is_redacted_when_locked() -> None:
    env = Env()
    env.engine.add(FakeMacro("startup"))
    env.engine.start()
    state = TopicState(
        status=TopicStatus.OK,
        updated_at=env.clock.now(),
        data=env.published[-1].model_dump(mode="json"),
    )
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_topic(
        TOPIC, state, active=False
    )
    assert projected.status == TopicStatus.REDACTED
    assert projected.data is None
