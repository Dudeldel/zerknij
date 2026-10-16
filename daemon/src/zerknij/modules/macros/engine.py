"""Macro engine (spec §10.1): one macro instance at a time, the `macros` topic, `macro.finished`.

Every run is a separate engine task. The caller (`macro.run` from a WS client or HTTP) waits for it
through `asyncio.shield`, so cancelling the caller, e.g. when the client disconnects, does not
interrupt the macro. Only `close()` interrupts it, when the daemon stops.
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import structlog
from pydantic import ValidationError

from zerknij.core.actions import ActionError
from zerknij.core.clock import Clock
from zerknij.core.events import EventBus
from zerknij.modules.macros.look import FAVORITES_MAX
from zerknij.modules.macros.model import (
    ErrorBody,
    LastRun,
    Macro,
    MacroInfo,
    MacroOutcome,
    MacrosData,
)

log = structlog.get_logger(__name__)

TOPIC = "macros"
CLOSE_TIMEOUT_S = 1.0
CLOSING_MESSAGE = "Daemon kończy pracę"


def _cancel_requested() -> bool:
    """Whether someone cancelled the current task (and not just the future it is waiting on)."""
    current = asyncio.current_task()
    return current is not None and current.cancelling() > 0


def _crashed(macro_id: str, exc: BaseException) -> MacroOutcome:
    # Called in an `except` block: traceback only to the log, the client gets the class name (§11).
    log.exception("macro_crashed", macro=macro_id)
    error = ErrorBody(
        code="failed", message=f"{macro_id}: nieoczekiwany błąd ({type(exc).__name__})"
    )
    return MacroOutcome(ok=False, result=None, error=error)


@dataclass
class _Entry:
    macro: Macro
    running: bool = False
    last_run: LastRun | None = None


class MacroEngine:
    def __init__(
        self,
        *,
        publish: Callable[[MacrosData], None],
        events: EventBus,
        clock: Clock,
        initial: Callable[[], dict[str, Any] | None],
        favorites: Sequence[str] | None = None,
    ) -> None:
        self._publish = publish
        self._events = events
        self._clock = clock
        self._initial = initial
        # `None`: the first `FAVORITES_MAX` macros; a list (also empty): exactly that list.
        self._favorites = None if favorites is None else list(favorites)
        self._entries: dict[str, _Entry] = {}
        self._tasks: dict[str, asyncio.Task[MacroOutcome]] = {}
        self._closed = False

    def add(self, macro: Macro) -> None:
        """Insertion order is the order in the topic."""
        if macro.id in self._entries:
            raise ValueError(f"Makro {macro.id} już dodane")
        self._entries[macro.id] = _Entry(macro)

    def ids(self) -> list[str]:
        return list(self._entries)

    def favorites(self) -> list[str]:
        """Favorites for the topic: from the config in its order (only macros present in the
        engine).
        """
        if self._favorites is None:
            return list(self._entries)[:FAVORITES_MAX]
        return [macro_id for macro_id in self._favorites if macro_id in self._entries]

    def running(self, macro_id: str) -> bool:
        entry = self._entries.get(macro_id)
        return entry is not None and entry.running

    def start(self) -> None:
        """`last_run` from the data restored from the database (known ids, valid entries), then
        publication.
        """
        data = self._initial()
        saved = data.get("macros") if isinstance(data, dict) else None
        for item in saved if isinstance(saved, list) else []:
            if not isinstance(item, dict):
                continue
            macro_id = item.get("id")
            entry = self._entries.get(macro_id) if isinstance(macro_id, str) else None
            if entry is None:
                continue
            try:
                entry.last_run = LastRun.model_validate(item.get("last_run"))
            except ValidationError:
                continue
        self._publish_state()

    async def run(self, macro_id: str) -> dict[str, Any]:
        if self._closed:
            raise ActionError("unavailable", CLOSING_MESSAGE)
        entry = self._entries.get(macro_id)
        if entry is None:
            raise ActionError("not_found", f"Nieznane makro: {macro_id}")
        if entry.running:
            raise ActionError("busy", f"Makro {macro_id} już działa")
        entry.running = True
        self._publish_state()
        task = asyncio.create_task(self._execute(entry), name=f"macro:{macro_id}")
        self._tasks[macro_id] = task
        try:
            outcome = await asyncio.shield(task)
        except asyncio.CancelledError:
            if self._closed and task.cancelled() and not _cancel_requested():
                # The macro was interrupted by `close()`, not the caller: a plain action error
                # instead of cancellation.
                raise ActionError("unavailable", CLOSING_MESSAGE) from None
            raise
        if outcome.result is None:
            assert outcome.error is not None  # a macro failure always carries an error
            raise ActionError(outcome.error.code, outcome.error.message)
        return outcome.result

    async def _execute(self, entry: _Entry) -> MacroOutcome:
        macro_id = entry.macro.id
        try:
            try:
                outcome = await entry.macro.run()
            except asyncio.CancelledError as exc:
                if _cancel_requested():
                    raise  # `close()`: a cancelled macro does not publish
                # CancelledError without cancelling the macro task (e.g. someone else's cancelled
                # future).
                outcome = _crashed(macro_id, exc)
            except Exception as exc:
                outcome = _crashed(macro_id, exc)
        finally:
            entry.running = False
            self._tasks.pop(macro_id, None)
        if self._closed:
            # Interrupted or finished during shutdown: no publication and no event.
            return outcome
        entry.last_run = LastRun(at=self._clock.now(), ok=outcome.ok, error=outcome.error)
        self._publish_state()
        self._events.emit(
            "macro.finished", {"id": macro_id, "ok": outcome.ok, "result": outcome.result}
        )
        log.info("macro_finished", macro=macro_id, ok=outcome.ok)
        return outcome

    async def close(self) -> None:
        """Cancels running macros and waits for them at most `CLOSE_TIMEOUT_S` (budget §11)."""
        self._closed = True
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=CLOSE_TIMEOUT_S)
        if pending:
            log.warning("macro_close_timeout", macros=sorted(task.get_name() for task in pending))

    def _publish_state(self) -> None:
        self._publish(
            MacrosData(
                macros=[
                    MacroInfo(
                        id=macro_id,
                        label=entry.macro.label,
                        icon=entry.macro.icon,
                        color=entry.macro.color,
                        running=entry.running,
                        last_run=entry.last_run,
                    )
                    for macro_id, entry in self._entries.items()
                ],
                favorites=self.favorites(),
            )
        )
