"""`codex_sessions` topic: Codex CLI sessions from hooks, enriched by the Codex daemon.

The source polls nothing: hooks call `handle_hook` (from the event loop thread), and `run`
publishes the saved sessions, removes expired ones and runs the Codex daemon watcher, which calls
`handle_thread_status`, `handle_thread_closed` and `daemon_lost`. The join key is the thread id,
equal to the hooks' `session_id` (D0, L6); threads not known from hooks are ignored. State is
also kept in SQLite (the module's `codex_sessions` table) so that a daemon restart does not lose
sessions; a state the Codex daemon set comes back as working, since nothing would clear it.
"""

import asyncio
import sqlite3
from collections.abc import Callable
from functools import partial
from pathlib import Path

import structlog

from zerknij.core.clock import Clock
from zerknij.core.events import EventBus
from zerknij.core.projects import project_name
from zerknij.core.store import StateStore
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.modules.codex.sessions_logic import (
    CodexHook,
    CodexSession,
    CodexSessionItem,
    CodexSessionsData,
    CodexSessionState,
    Outcome,
    ThreadStatus,
    after_daemon_lost,
    apply_hook,
    apply_thread_status,
    is_expired,
)
from zerknij.modules.codex.store import CodexSessionRow, CodexSessionStore
from zerknij.modules.codex.watcher import CodexDaemonWatcher

log = structlog.get_logger(__name__)

PRUNE_PERIOD_S = 60.0


class CodexSessionsSource(EventSource):
    topic = "codex_sessions"

    def __init__(
        self,
        store: StateStore,
        events: EventBus,
        sessions: CodexSessionStore,
        clock: Clock,
        *,
        max_items: int,
        prune_period_s: float = PRUNE_PERIOD_S,
        daemon_socket: Path | None = None,
        client_version: str = "0",
    ) -> None:
        self._store = store
        self._events = events
        self._table = sessions
        self._clock = clock
        self._max_items = max_items
        self._prune_period_s = prune_period_s
        self._daemon_socket = daemon_socket  # None: no watcher
        self._client_version = client_version
        self._sessions: dict[str, CodexSession] = {}
        self._load()

    def _load(self) -> None:
        try:
            rows = self._table.load()
        except sqlite3.Error as exc:
            log.warning("codex_session_load_failed", error=type(exc).__name__)
            return
        for row in rows:
            try:
                state = CodexSessionState(row.state)
            except ValueError:
                log.warning("codex_session_row_skipped", session_id=row.id, error="UnknownState")
                continue
            loaded = CodexSession(
                row.id, row.project, state, row.since, row.last_event_at, row.daemon_flag
            )
            session = after_daemon_lost(loaded, now=self._clock.now())
            self._sessions[row.id] = session
            if session != loaded:
                self._persist(partial(self._table.upsert, _row(session)))

    def handle_hook(self, hook: CodexHook) -> None:
        """Applies a hook: in-memory state, SQLite, topic and event, before returning.

        Expired sessions are pruned first, so a hook for one sees an unknown session (no
        `codex.finished` from a session that has already expired).
        """
        changed = self._prune()
        current = self._sessions.get(hook.session_id)
        outcome = apply_hook(current, hook, now=self._clock.now(), project_of=project_name)
        self._apply(hook.session_id, current, outcome, changed=changed)

    def handle_thread_status(self, thread_id: str, status: ThreadStatus) -> None:
        """Applies a thread status from the Codex daemon to a session known from hooks."""
        changed = self._prune()
        current = self._sessions.get(thread_id)
        if current is None:
            if changed:
                self._publish()
            return
        outcome = apply_thread_status(current, status, now=self._clock.now())
        self._apply(thread_id, current, outcome, changed=changed)

    def handle_thread_closed(self, thread_id: str) -> None:
        """A thread the Codex daemon closed: its session is removed at once, as on `SessionEnd`."""
        changed = self._prune()
        current = self._sessions.get(thread_id)
        self._apply(thread_id, current, Outcome(None, None), changed=changed)

    def daemon_lost(self) -> None:
        """The Codex daemon is gone: the states it set go back to working (no event)."""
        now = self._clock.now()
        changed = False
        for session_id, session in list(self._sessions.items()):
            restored = after_daemon_lost(session, now=now)
            if restored != session:
                self._sessions[session_id] = restored
                self._persist(partial(self._table.upsert, _row(restored)))
                changed = True
        if changed:
            self._publish()

    def _apply(
        self, session_id: str, current: CodexSession | None, outcome: Outcome, *, changed: bool
    ) -> None:
        """Stores an outcome (memory, SQLite, topic), then emits its event."""
        if outcome.session is None:
            if current is not None:
                del self._sessions[session_id]
                self._persist(partial(self._table.delete, session_id))
                changed = True
        elif outcome.session != current:
            self._sessions[session_id] = outcome.session
            self._persist(partial(self._table.upsert, _row(outcome.session)))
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
        if self._daemon_socket is None:
            await self._prune_loop(ctx)
            return
        watcher = CodexDaemonWatcher(
            self._daemon_socket,
            on_status=self.handle_thread_status,
            on_closed=self.handle_thread_closed,
            on_lost=self.daemon_lost,
            client_version=self._client_version,
        )
        # The watcher never raises: only the prune loop can end this, and then the watcher is
        # cancelled with it (as on stop).
        async with asyncio.TaskGroup() as group:
            group.create_task(watcher.run(), name="codex-daemon-watcher")
            await self._prune_loop(ctx)

    async def _prune_loop(self, ctx: SourceContext) -> None:
        while True:
            await ctx.sleep(self._prune_period_s)
            if self._prune():
                self._publish()

    def _prune(self) -> bool:
        """Removes expired sessions (`is_expired`); returns whether anything was removed."""
        now = self._clock.now()
        expired = [s.id for s in self._sessions.values() if is_expired(s, now)]
        for session_id in expired:
            del self._sessions[session_id]
            self._persist(partial(self._table.delete, session_id))
        return bool(expired)

    def _persist(self, write: Callable[[], None]) -> None:
        # The DB is a cache: its error must not stop the state, the topic or the events.
        try:
            write()
        except sqlite3.Error as exc:
            log.warning("codex_session_persist_failed", error=type(exc).__name__)

    def _publish(self) -> None:
        ordered = sorted(
            self._sessions.values(), key=lambda s: (-s.last_event_at.timestamp(), s.id)
        )
        items = [
            CodexSessionItem(id=s.id, project=s.project, state=s.state, since=s.since)
            for s in ordered[: self._max_items]
        ]
        self._store.publish(self.topic, CodexSessionsData(sessions=items))


def _row(session: CodexSession) -> CodexSessionRow:
    return CodexSessionRow(
        session.id,
        session.project,
        session.state.value,
        session.since,
        session.last_event_at,
        daemon_flag=session.daemon_flag,
    )
