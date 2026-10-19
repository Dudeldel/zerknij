"""The module's own `codex_sessions` table in the daemon's state database.

It holds only what the topic holds (id, project, state, timestamps) plus the daemon flag; no
working directory and nothing else from a hook body. Like the rest of the state database it is a
cache: the source logs its errors and carries on.
"""

import sqlite3
from datetime import datetime
from typing import NamedTuple

import structlog

log = structlog.get_logger(__name__)

_SCHEMA = """CREATE TABLE IF NOT EXISTS codex_sessions (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    state TEXT NOT NULL,
    since TEXT NOT NULL,
    last_event_at TEXT NOT NULL,
    daemon_flag INTEGER NOT NULL DEFAULT 0
)"""


class CodexSessionRow(NamedTuple):
    """Codex session row. `state` is a raw string, validated by the source."""

    id: str
    project: str
    state: str
    since: datetime
    last_event_at: datetime
    daemon_flag: bool = False


class CodexSessionStore:
    """The `codex_sessions` table on the daemon's connection (`Database.connection`)."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._conn = connection

    def create(self) -> None:
        """Creates the table when it does not exist yet; raises `sqlite3.Error`."""
        self._conn.execute(_SCHEMA)
        self._conn.commit()

    def upsert(self, row: CodexSessionRow) -> None:
        self._conn.execute(
            "INSERT INTO codex_sessions(id, project, state, since, last_event_at, daemon_flag) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
            "project = excluded.project, state = excluded.state, since = excluded.since, "
            "last_event_at = excluded.last_event_at, daemon_flag = excluded.daemon_flag",
            (
                row.id,
                row.project,
                row.state,
                row.since.isoformat(),
                row.last_event_at.isoformat(),
                int(row.daemon_flag),
            ),
        )
        self._conn.commit()

    def delete(self, session_id: str) -> None:
        self._conn.execute("DELETE FROM codex_sessions WHERE id = ?", (session_id,))
        self._conn.commit()

    def load(self) -> list[CodexSessionRow]:
        """Saved sessions. A row with an unreadable date is skipped with a log entry (only `id`)."""
        rows: list[CodexSessionRow] = []
        query = "SELECT id, project, state, since, last_event_at, daemon_flag FROM codex_sessions"
        for session_id, project, state, since, last_event_at, flag in self._conn.execute(query):
            try:
                parsed_since = datetime.fromisoformat(since)
                parsed_last = datetime.fromisoformat(last_event_at)
            except (TypeError, ValueError) as exc:
                log.warning(
                    "codex_session_row_skipped", session_id=session_id, error=type(exc).__name__
                )
                continue
            if parsed_since.tzinfo is None or parsed_last.tzinfo is None:
                # A time without a timezone cannot be compared with the daemon's clock.
                log.warning(
                    "codex_session_row_skipped", session_id=session_id, error="NaiveDatetime"
                )
                continue
            rows.append(
                CodexSessionRow(
                    session_id, project, state, parsed_since, parsed_last, daemon_flag=bool(flag)
                )
            )
        return rows
