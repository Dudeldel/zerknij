"""`claude_sessions` topic (spec §7.12): Claude Code sessions from hooks.

The source polls nothing: hooks call `handle_hook` (from the event loop thread), and `run` only
loads the saved sessions and cleans up expired ones. State is also kept in SQLite (the module's
`claude_sessions` table) so that a daemon restart does not lose sessions.
"""

import os
import sqlite3
from collections.abc import Callable
from functools import partial
from pathlib import PurePosixPath

import structlog

from zerknij.core.clock import Clock
from zerknij.core.events import EventBus
from zerknij.core.store import StateStore
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.modules.claude.sessions_logic import (
    STALE_AFTER,
    ClaudeHook,
    ClaudeSession,
    ClaudeSessionItem,
    ClaudeSessionsData,
    ClaudeSessionState,
    apply_hook,
)
from zerknij.modules.claude.store import ClaudeSessionRow, ClaudeSessionStore

log = structlog.get_logger(__name__)

PRUNE_PERIOD_S = 60.0


def project_name(cwd: str) -> str:
    """Project name: the directory with `.git` (a directory or a file) closest to `cwd`.

    With no match, with a nonexistent or relative path and no permissions: the last component of
    `cwd`. Does not raise exceptions and does not start subprocesses.
    """
    path = PurePosixPath(cwd)
    if path.is_absolute():
        for directory in (path, *path.parents):
            # `os.path.lexists` returns False also on missing permissions and NUL characters in the
            # path.
            if os.path.lexists(directory / ".git"):
                return directory.name or "/"
    return path.name or cwd


class ClaudeSessionsSource(EventSource):
    topic = "claude_sessions"

    def __init__(
        self,
        store: StateStore,
        events: EventBus,
        sessions: ClaudeSessionStore,
        clock: Clock,
        *,
        max_items: int,
        prune_period_s: float = PRUNE_PERIOD_S,
    ) -> None:
        self._store = store
        self._events = events
        self._table = sessions
        self._clock = clock
        self._max_items = max_items
        self._prune_period_s = prune_period_s
        self._sessions: dict[str, ClaudeSession] = {}
        self._load()

    def _load(self) -> None:
        try:
            rows = self._table.load()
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
        """Applies a hook: in-memory state, SQLite, topic and event, before returning."""
        current = self._sessions.get(hook.session_id)
        outcome = apply_hook(current, hook, now=self._clock.now(), project_of=project_name)
        changed = False
        if outcome.session is None:
            if current is not None:
                del self._sessions[hook.session_id]
                self._persist(partial(self._table.delete, hook.session_id))
                changed = True
        elif outcome.session != current:
            self._sessions[hook.session_id] = outcome.session
            self._persist(partial(self._table.upsert, _row(outcome.session)))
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
        """Removes sessions with no events since `STALE_AFTER`; returns whether anything was
        removed.
        """
        now = self._clock.now()
        stale = [s.id for s in self._sessions.values() if now - s.last_event_at >= STALE_AFTER]
        for session_id in stale:
            del self._sessions[session_id]
            self._persist(partial(self._table.delete, session_id))
        return bool(stale)

    def _persist(self, write: Callable[[], None]) -> None:
        # The DB is a cache: its error must not stop the state, the topic or the events.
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
