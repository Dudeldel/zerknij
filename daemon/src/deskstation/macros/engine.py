"""Silnik makr (spec §10.1): jedna instancja makra naraz, temat `macros`, `macro.finished`.

Każde uruchomienie to własne zadanie silnika. Wołający (`macro.run` z klienta WS albo HTTP) czeka
na nie przez `asyncio.shield`, więc jego anulowanie, np. przy rozłączeniu klienta, nie przerywa
makra. Przerywa je tylko `close()` przy zatrzymaniu daemona.
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import structlog
from pydantic import ValidationError

from deskstation.core.actions import ActionError
from deskstation.core.clock import Clock
from deskstation.core.events import EventBus
from deskstation.macros.look import FAVORITES_MAX
from deskstation.macros.model import ErrorBody, LastRun, Macro, MacroInfo, MacroOutcome, MacrosData

log = structlog.get_logger(__name__)

TOPIC = "macros"
CLOSE_TIMEOUT_S = 1.0
CLOSING_MESSAGE = "Daemon kończy pracę"


def _cancel_requested() -> bool:
    """Czy ktoś anulował bieżące zadanie (a nie tylko future, na którą ono czeka)."""
    current = asyncio.current_task()
    return current is not None and current.cancelling() > 0


def _crashed(macro_id: str, exc: BaseException) -> MacroOutcome:
    # Wywoływane w bloku `except`: traceback tylko do logu, klient dostaje nazwę klasy (§11).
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
        # `None`: pierwsze `FAVORITES_MAX` makr; lista (także pusta): dokładnie ta lista.
        self._favorites = None if favorites is None else list(favorites)
        self._entries: dict[str, _Entry] = {}
        self._tasks: dict[str, asyncio.Task[MacroOutcome]] = {}
        self._closed = False

    def add(self, macro: Macro) -> None:
        """Kolejność dodania to kolejność w temacie."""
        if macro.id in self._entries:
            raise ValueError(f"Makro {macro.id} już dodane")
        self._entries[macro.id] = _Entry(macro)

    def ids(self) -> list[str]:
        return list(self._entries)

    def favorites(self) -> list[str]:
        """Ulubione do tematu: z configu w jego kolejności (tylko makra obecne w silniku)."""
        if self._favorites is None:
            return list(self._entries)[:FAVORITES_MAX]
        return [macro_id for macro_id in self._favorites if macro_id in self._entries]

    def running(self, macro_id: str) -> bool:
        entry = self._entries.get(macro_id)
        return entry is not None and entry.running

    def start(self) -> None:
        """`last_run` z danych przywróconych z bazy (znane id, poprawne wpisy), potem publikacja."""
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
                # Makro przerwał `close()`, nie wołającego: zwykły błąd akcji zamiast anulowania.
                raise ActionError("unavailable", CLOSING_MESSAGE) from None
            raise
        if outcome.result is None:
            assert outcome.error is not None  # awaria makra zawsze niesie błąd
            raise ActionError(outcome.error.code, outcome.error.message)
        return outcome.result

    async def _execute(self, entry: _Entry) -> MacroOutcome:
        macro_id = entry.macro.id
        try:
            try:
                outcome = await entry.macro.run()
            except asyncio.CancelledError as exc:
                if _cancel_requested():
                    raise  # `close()`: anulowane makro nie publikuje
                # CancelledError bez anulowania zadania makra (np. cudza anulowana future).
                outcome = _crashed(macro_id, exc)
            except Exception as exc:
                outcome = _crashed(macro_id, exc)
        finally:
            entry.running = False
            self._tasks.pop(macro_id, None)
        if self._closed:
            # Przerwane albo zakończone w trakcie zamykania: bez publikacji i zdarzenia.
            return outcome
        entry.last_run = LastRun(at=self._clock.now(), ok=outcome.ok, error=outcome.error)
        self._publish_state()
        self._events.emit(
            "macro.finished", {"id": macro_id, "ok": outcome.ok, "result": outcome.result}
        )
        log.info("macro_finished", macro=macro_id, ok=outcome.ok)
        return outcome

    async def close(self) -> None:
        """Anuluje działające makra i czeka na nie najwyżej `CLOSE_TIMEOUT_S` (budżet §11)."""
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
