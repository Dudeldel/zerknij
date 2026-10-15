"""Persistent daemon state in SQLite: the last good state of topics and sets of seen IDs.

The database is a cache, so its corruption must not stop the daemon: a corrupted file is set aside
(`state.db.corrupt-<time>`) and created anew, and an unreadable topic row is skipped.
"""

import json
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

import structlog

log = structlog.get_logger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS topics (
    name TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seen (
    topic TEXT NOT NULL,
    item_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    PRIMARY KEY (topic, item_id)
);
CREATE TABLE IF NOT EXISTS seen_seeded (
    topic TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS claude_sessions (
    id TEXT PRIMARY KEY,
    cwd TEXT NOT NULL,
    project TEXT NOT NULL,
    state TEXT NOT NULL,
    since TEXT NOT NULL,
    last_event_at TEXT NOT NULL
);
"""

# SQLite codes meaning a corrupted file. With other errors (lock, permissions, disk) the file stays
# in place: that is not corruption, and setting it aside would lose good data.
_CORRUPTION_CODES = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})


class ClaudeSessionRow(NamedTuple):
    """Claude Code session row (spec §7.12). `state` is a raw string, validated by the source."""

    id: str
    cwd: str
    project: str
    state: str
    since: datetime
    last_event_at: datetime


class _CorruptFileError(sqlite3.DatabaseError):
    """`PRAGMA quick_check` found corruption that merely opening the file does not report."""


def _is_corruption(exc: sqlite3.DatabaseError) -> bool:
    if isinstance(exc, _CorruptFileError):
        return True
    # Errors reported by the module itself (e.g. a closed database) have no SQLite code.
    return (getattr(exc, "sqlite_errorcode", 0) & 0xFF) in _CORRUPTION_CODES


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)
    conn.commit()


def _open_file(path: Path) -> sqlite3.Connection:
    # File with 0600 permissions from the start; chmod fixes an existing file that has others.
    os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
    os.chmod(path, 0o600)
    # Only this process writes, so a short timeout does not block the event loop.
    conn = sqlite3.connect(str(path), timeout=0.1)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        # NORMAL in WAL mode is consistent after a crash; FULL would cost an fsync on every commit.
        conn.execute("PRAGMA synchronous=NORMAL")
        # A corrupted page gives no error on open, only on write or read.
        problems = [row[0] for row in conn.execute("PRAGMA quick_check")]
        if problems != ["ok"]:
            raise _CorruptFileError(problems[0])
        _create_schema(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _move_aside(path: Path) -> Path:
    """Moves the corrupted file aside for inspection; returns its new path.

    The -wal and -shm files are removed by closing the connection, and SQLite ignores their
    leftovers next to a new, empty file.
    """
    target = path.with_name(f"{path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
    os.replace(path, target)
    return target


class Database:
    def __init__(self, path: Path | None) -> None:
        """`path=None` opens an in-memory database (tests).

        A corrupted file is set aside and created anew. Other open errors go to the caller.
        """
        if path is None:
            self._conn = sqlite3.connect(":memory:")
            _create_schema(self._conn)
            return
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            self._conn = _open_file(path)
        except sqlite3.DatabaseError as exc:
            if not _is_corruption(exc):
                raise
            moved = _move_aside(path)
            log.error("state_db_corrupt", path=str(path), moved_to=str(moved), error=str(exc))
            self._conn = _open_file(path)

    @property
    def connection(self) -> sqlite3.Connection:
        """The connection, for tables a module owns (it creates them and commits its writes).

        Same rules as the rest of this class: used only from the event loop's thread, and a
        locked database waits at most the short connect timeout.
        """
        return self._conn

    def close(self) -> None:
        self._conn.close()

    def save_topic(self, name: str, data: dict[str, Any], updated_at: datetime) -> None:
        self._conn.execute(
            "INSERT INTO topics(name, data, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET "
            "data = excluded.data, updated_at = excluded.updated_at",
            (name, json.dumps(data, ensure_ascii=False), updated_at.isoformat()),
        )
        self._conn.commit()

    def load_topics(self) -> dict[str, tuple[dict[str, Any], datetime]]:
        """Saved topics. An unreadable row is skipped with a log entry (without content)."""
        topics: dict[str, tuple[dict[str, Any], datetime]] = {}
        for name, data, ts in self._conn.execute("SELECT name, data, updated_at FROM topics"):
            try:
                parsed = json.loads(data)
                updated_at = datetime.fromisoformat(ts)
            except (TypeError, ValueError, RecursionError) as exc:
                log.warning("state_row_skipped", topic=name, error=type(exc).__name__)
                continue
            if not isinstance(parsed, dict):
                log.warning("state_row_skipped", topic=name, error=type(parsed).__name__)
                continue
            topics[name] = (parsed, updated_at)
        return topics

    def is_seeded(self, topic: str) -> bool:
        row = self._conn.execute("SELECT 1 FROM seen_seeded WHERE topic = ?", (topic,)).fetchone()
        return row is not None

    def mark_seeded(self, topic: str) -> None:
        self._conn.execute("INSERT OR IGNORE INTO seen_seeded(topic) VALUES (?)", (topic,))
        self._conn.commit()

    def seen_ids(self, topic: str) -> set[str]:
        rows = self._conn.execute("SELECT item_id FROM seen WHERE topic = ?", (topic,)).fetchall()
        return {row[0] for row in rows}

    def add_seen(self, topic: str, ids: list[str]) -> None:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM seen WHERE topic = ?", (topic,)
        ).fetchone()
        start = int(row[0]) + 1
        self._conn.executemany(
            "INSERT INTO seen(topic, item_id, seq) VALUES (?, ?, ?) "
            "ON CONFLICT(topic, item_id) DO UPDATE SET seq = excluded.seq",
            [(topic, item_id, start + offset) for offset, item_id in enumerate(ids)],
        )
        self._conn.commit()

    def prune_seen(self, topic: str, keep: int) -> None:
        self._conn.execute(
            "DELETE FROM seen WHERE topic = ? AND seq NOT IN "
            "(SELECT seq FROM seen WHERE topic = ? ORDER BY seq DESC LIMIT ?)",
            (topic, topic, keep),
        )
        self._conn.commit()

    def upsert_claude_session(self, row: ClaudeSessionRow) -> None:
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

    def delete_claude_session(self, session_id: str) -> None:
        self._conn.execute("DELETE FROM claude_sessions WHERE id = ?", (session_id,))
        self._conn.commit()

    def load_claude_sessions(self) -> list[ClaudeSessionRow]:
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
