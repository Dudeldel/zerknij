"""The module's `claude_sessions` table: created by the module, kept from the core schema."""

import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
import structlog

from tests.helpers.wait import wait_until
from tests.test_app import NO_BUS, make_daemon
from zerknij.core.clock import SystemClock
from zerknij.core.db import Database
from zerknij.modules.claude.store import ClaudeSessionRow, ClaudeSessionStore

pytestmark = pytest.mark.linux_only

# The table exactly as the core schema created it before the module owned it.
PRE_MIGRATION_TABLE = """
CREATE TABLE IF NOT EXISTS claude_sessions (
    id TEXT PRIMARY KEY,
    cwd TEXT NOT NULL,
    project TEXT NOT NULL,
    state TEXT NOT NULL,
    since TEXT NOT NULL,
    last_event_at TEXT NOT NULL
);
"""


def tables(db: Database) -> set[str]:
    rows = db.connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {name for (name,) in rows}


def columns(db: Database) -> list[tuple[str, str, int, int]]:
    rows = db.connection.execute("PRAGMA table_info(claude_sessions)").fetchall()
    return [(name, kind, notnull, pk) for _, name, kind, notnull, _, pk in rows]


def test_core_database_no_longer_creates_the_table(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    try:
        assert tables(db) == {"topics", "seen", "seen_seeded"}
    finally:
        db.close()


def test_module_table_has_the_core_schema_columns(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    old = sqlite3.connect(":memory:")
    try:
        ClaudeSessionStore(db.connection).create()
        old.executescript(PRE_MIGRATION_TABLE)
        expected = old.execute("PRAGMA table_info(claude_sessions)").fetchall()
        assert db.connection.execute("PRAGMA table_info(claude_sessions)").fetchall() == expected
        assert columns(db)[0] == ("id", "TEXT", 0, 1)
    finally:
        old.close()
        db.close()


def test_create_twice_keeps_the_rows() -> None:
    db = Database(None)
    table = ClaudeSessionStore(db.connection)
    table.create()
    now = SystemClock().now()
    table.upsert(ClaudeSessionRow("s1", "/w/r", "r", "idle", now, now))
    table.create()
    assert [row.id for row in table.load()] == ["s1"]
    db.close()


def pre_migration_database(path: Path, row: ClaudeSessionRow) -> None:
    """A state database written before the module existed: the old table and one session."""
    conn = sqlite3.connect(path)
    try:
        conn.executescript(PRE_MIGRATION_TABLE)
        conn.execute(
            "INSERT INTO claude_sessions VALUES (?, ?, ?, ?, ?, ?)",
            (
                row.id,
                row.cwd,
                row.project,
                row.state,
                row.since.isoformat(),
                row.last_event_at.isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


async def test_module_loads_a_session_from_a_pre_migration_database(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    now = SystemClock().now()
    row = ClaudeSessionRow(
        "s1", "/w/projekt", "projekt", "working", now - timedelta(minutes=5), now
    )
    pre_migration_database(path, row)
    daemon = make_daemon(NO_BUS, path)
    await daemon.start()
    try:

        def sessions() -> list[dict[str, object]] | None:
            state = daemon.store.get("claude_sessions")
            return None if state is None or state.data is None else state.data["sessions"]

        await wait_until(lambda: bool(sessions()))
        [session] = sessions() or []
        assert (session["id"], session["project"], session["state"]) == (
            "s1",
            "projekt",
            "working",
        )
        assert [r.id for r in ClaudeSessionStore(daemon.db.connection).load()] == ["s1"]
    finally:
        await daemon.stop()


def test_table_failure_is_logged_and_the_module_still_builds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(self: ClaudeSessionStore) -> None:
        raise sqlite3.OperationalError("disk I/O error: /sekret/sciezka")

    monkeypatch.setattr(ClaudeSessionStore, "create", broken)
    with structlog.testing.capture_logs() as logs:
        daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        assert [s.topic for s in daemon.module("claude").sources] == [
            "claude_sessions",
            "claude_usage",
        ]
        failed = [e for e in logs if e["event"] == "claude_session_table_failed"]
        assert failed == [
            {
                "event": "claude_session_table_failed",
                "log_level": "warning",
                "error": "OperationalError",
            }
        ]
        assert "sekret" not in repr(logs)
    finally:
        daemon.db.close()
