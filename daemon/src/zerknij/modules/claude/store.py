"""The module's own `claude_sessions` table in the daemon's state database (spec §7.12).

The table name and columns are those of the core schema before the module existed, and the table
is created with `CREATE TABLE IF NOT EXISTS`, so an existing database keeps its sessions. Like
the rest of the state database it is a cache: the source logs its errors and carries on.
"""

import sqlite3
from datetime import datetime
from typing import NamedTuple

import structlog

log = structlog.get_logger(__name__)

_SCHEMA = """CREATE TABLE IF NOT EXISTS claude_sessions (
    id TEXT PRIMARY KEY,
    cwd TEXT NOT NULL,
    project TEXT NOT NULL,
    state TEXT NOT NULL,
    since TEXT NOT NULL,
    last_event_at TEXT NOT NULL
)"""


class ClaudeSessionRow(NamedTuple):
    """Claude Code session row (spec §7.12). `state` is a raw string, validated by the source."""

    id: str
    cwd: str
    project: str
    state: str
    since: datetime
    last_event_at: datetime


class ClaudeSessionStore:
    """The `claude_sessions` table on the daemon's connection (`Database.connection`)."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._conn = connection

    def create(self) -> None:
        """Creates the table when it does not exist yet; raises `sqlite3.Error`."""
        self._conn.execute(_SCHEMA)
        self._conn.commit()

    def upsert(self, row: ClaudeSessionRow) -> None:
        self._conn.execute(
            "INSERT INTO claude_sessions(id, cwd, project, state, since, last_event_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
            "cwd = excluded.cwd, project = excluded.project, state = excluded.state, "
            "since = excluded.since, last_event_at = excluded.last_event_at",
            (
                row.id,
                row.cwd,
                row.project,
                row.state,
                row.since.isoformat(),
                row.last_event_at.isoformat(),
            ),
        )
        self._conn.commit()

    def delete(self, session_id: str) -> None:
        self._conn.execute("DELETE FROM claude_sessions WHERE id = ?", (session_id,))
        self._conn.commit()

    def load(self) -> list[ClaudeSessionRow]:
        """Saved sessions. A row with an unreadable date is skipped with a log entry (only `id`)."""
        rows: list[ClaudeSessionRow] = []
        query = "SELECT id, cwd, project, state, since, last_event_at FROM claude_sessions"
        for session_id, cwd, project, state, since, last_event_at in self._conn.execute(query):
            try:
                parsed_since = datetime.fromisoformat(since)
                parsed_last = datetime.fromisoformat(last_event_at)
            except (TypeError, ValueError) as exc:
                log.warning(
                    "claude_session_row_skipped", session_id=session_id, error=type(exc).__name__
                )
                continue
            if parsed_since.tzinfo is None or parsed_last.tzinfo is None:
                # A time without a timezone cannot be compared with the daemon's clock.
                log.warning(
                    "claude_session_row_skipped", session_id=session_id, error="NaiveDatetime"
                )
                continue
            rows.append(
                ClaudeSessionRow(session_id, cwd, project, state, parsed_since, parsed_last)
            )
        return rows
