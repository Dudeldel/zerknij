"""Temat `claude_sessions` (spec §7.12): sesje Claude Code z hooków.

Źródło nie odpytuje niczego: hooki wołają `handle_hook` (z wątku pętli zdarzeń), a `run` tylko
wczytuje zapisane sesje i sprząta przeterminowane. Stan trzyma się też w SQLite, żeby restart
daemona nie gubił sesji.
"""

import os
import sqlite3
from collections.abc import Callable
from functools import partial
from pathlib import PurePosixPath

import structlog

from deskstation.core.clock import Clock
from deskstation.core.db import ClaudeSessionRow, Database
from deskstation.core.events import EventBus
from deskstation.core.store import StateStore
from deskstation.core.supervisor import EventSource, SourceContext
from deskstation.sources.claude_sessions_logic import (
    STALE_AFTER,
    ClaudeHook,
    ClaudeSession,
    ClaudeSessionItem,
    ClaudeSessionsData,
    ClaudeSessionState,
    apply_hook,
)

log = structlog.get_logger(__name__)

PRUNE_PERIOD_S = 60.0


def project_name(cwd: str) -> str:
    """Nazwa projektu: katalog z `.git` (katalogiem albo plikiem) najbliżej `cwd`.

    Bez trafienia, przy nieistniejącej albo względnej ścieżce i braku praw: ostatni człon `cwd`.
    Nie rzuca wyjątków i nie uruchamia podprocesów.
    """
    path = PurePosixPath(cwd)
    if path.is_absolute():
        for directory in (path, *path.parents):
            # `os.path.lexists` zwraca False także przy braku praw i znakach NUL w ścieżce.
            if os.path.lexists(directory / ".git"):
                return directory.name or "/"
    return path.name or cwd


class ClaudeSessionsSource(EventSource):
    topic = "claude_sessions"

    def __init__(
        self,
        store: StateStore,
        events: EventBus,
        db: Database,
        clock: Clock,
        *,
        max_items: int,
        prune_period_s: float = PRUNE_PERIOD_S,
    ) -> None:
        self._store = store
        self._events = events
        self._db = db
        self._clock = clock
        self._max_items = max_items
        self._prune_period_s = prune_period_s
        self._sessions: dict[str, ClaudeSession] = {}
        self._load()

    def _load(self) -> None:
        try:
            rows = self._db.load_claude_sessions()
        except sqlite3.Error as exc:
            log.warning("claude_session_load_failed", error=type(exc).__name__)
            return
        for row in rows:
            try:
                state = ClaudeSessionState(row.state)
            except ValueError:
                log.warning("claude_session_row_skipped", session_id=row.id, error="UnknownState")
                continue
            self._sessions[row.id] = ClaudeSession(
                row.id, row.cwd, row.project, state, row.since, row.last_event_at
            )

    def handle_hook(self, hook: ClaudeHook) -> None:
        """Stosuje hook: stan w pamięci, SQLite, temat i zdarzenie, zanim wróci."""
        current = self._sessions.get(hook.session_id)
        outcome = apply_hook(current, hook, now=self._clock.now(), project_of=project_name)
        changed = False
        if outcome.session is None:
            if current is not None:
                del self._sessions[hook.session_id]
                self._persist(partial(self._db.delete_claude_session, hook.session_id))
                changed = True
        elif outcome.session != current:
            self._sessions[hook.session_id] = outcome.session
            self._persist(partial(self._db.upsert_claude_session, _row(outcome.session)))
            changed = True
        if self._prune():
            changed = True
        if changed:
            self._publish()
        if outcome.event is not None and outcome.session is not None:
            self._events.emit(
                outcome.event,
                {"session_id": outcome.session.id, "project": outcome.session.project},
            )

    async def run(self, ctx: SourceContext) -> None:
        self._prune()
        self._publish()
        while True:
            await ctx.sleep(self._prune_period_s)
            if self._prune():
                self._publish()

    def _prune(self) -> bool:
        """Usuwa sesje bez zdarzeń od `STALE_AFTER`; zwraca, czy coś usunięto."""
        now = self._clock.now()
        stale = [s.id for s in self._sessions.values() if now - s.last_event_at >= STALE_AFTER]
        for session_id in stale:
            del self._sessions[session_id]
            self._persist(partial(self._db.delete_claude_session, session_id))
        return bool(stale)

    def _persist(self, write: Callable[[], None]) -> None:
        # Baza to pamięć podręczna: jej błąd nie może zatrzymać stanu, tematu ani zdarzeń.
        try:
            write()
        except sqlite3.Error as exc:
            log.warning("claude_session_persist_failed", error=type(exc).__name__)

    def _publish(self) -> None:
        ordered = sorted(
            self._sessions.values(), key=lambda s: (-s.last_event_at.timestamp(), s.id)
        )
        items = [
            ClaudeSessionItem(id=s.id, project=s.project, cwd=s.cwd, state=s.state, since=s.since)
            for s in ordered[: self._max_items]
        ]
        self._store.publish(self.topic, ClaudeSessionsData(sessions=items))


def _row(session: ClaudeSession) -> ClaudeSessionRow:
    return ClaudeSessionRow(
        session.id,
        session.cwd,
        session.project,
        session.state.value,
        session.since,
        session.last_event_at,
    )
