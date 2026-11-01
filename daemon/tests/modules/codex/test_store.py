"""The module's `codex_sessions` table: a cache of the sessions, without `cwd`."""

import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
import structlog

from tests.helpers.clock import FakeClock
from tests.helpers.fake_codex import fake_codex_command
from tests.test_app import NO_BUS, make_daemon
from zerknij.core.db import Database
from zerknij.modules.codex.config import CodexConfig
from zerknij.modules.codex.store import CodexSessionRow, CodexSessionStore

pytestmark = pytest.mark.linux_only

NOW = FakeClock().now()


def row(session_id: str = "s1", state: str = "working", *, flag: bool = False) -> CodexSessionRow:
    return CodexSessionRow(
        session_id, "repo", state, NOW - timedelta(minutes=5), NOW, daemon_flag=flag
    )


def created(db: Database) -> CodexSessionStore:
    table = CodexSessionStore(db.connection)
    table.create()
    return table


def test_columns() -> None:
    db = Database(None)
    try:
        created(db)
        columns = db.connection.execute("PRAGMA table_info(codex_sessions)").fetchall()
        assert [
            (name, kind, notnull, default, pk) for _, name, kind, notnull, default, pk in columns
        ] == [
            ("id", "TEXT", 0, None, 1),
            ("project", "TEXT", 1, None, 0),
            ("state", "TEXT", 1, None, 0),
            ("since", "TEXT", 1, None, 0),
            ("last_event_at", "TEXT", 1, None, 0),
            ("daemon_flag", "INTEGER", 1, "0", 0),
        ]
    finally:
        db.close()


def test_create_twice_keeps_the_rows() -> None:
    db = Database(None)
    try:
        table = created(db)
        table.upsert(row())
        table.create()
        assert table.load() == [row()]
    finally:
        db.close()


def test_upsert_replaces_every_field() -> None:
    db = Database(None)
    try:
        table = created(db)
        table.upsert(row())
        later = CodexSessionRow(
            "s1",
            "inny",
            "waiting_input",
            NOW + timedelta(minutes=1),
            NOW + timedelta(minutes=2),
            daemon_flag=True,
        )
        table.upsert(later)
        assert table.load() == [later]
    finally:
        db.close()


def test_delete() -> None:
    db = Database(None)
    try:
        table = created(db)
        table.upsert(row("a"))
        table.upsert(row("b"))
        table.delete("a")
        table.delete("nie-ma")
        assert [r.id for r in table.load()] == ["b"]
    finally:
        db.close()


def test_load_keeps_the_timezone_and_the_flag() -> None:
    db = Database(None)
    try:
        table = created(db)
        table.upsert(row("a", flag=True))
        [loaded] = table.load()
        assert loaded.daemon_flag is True
        assert loaded.since.utcoffset() == NOW.utcoffset()
        assert loaded.last_event_at == NOW
    finally:
        db.close()


def test_bad_rows_are_skipped_with_only_the_id_logged() -> None:
    db = Database(None)
    try:
        table = created(db)
        table.upsert(row("good"))
        db.connection.execute(
            "INSERT INTO codex_sessions VALUES ('bad-date', 'SEKRET', 'idle', 'SEKRET', 'x', 0)"
        )
        db.connection.execute(
            "INSERT INTO codex_sessions VALUES "
            "('naive', 'SEKRET', 'idle', '2026-10-06T09:00:00', '2026-10-06T09:00:00', 0)"
        )
        db.connection.commit()
        with structlog.testing.capture_logs() as logs:
            loaded = table.load()
        assert [r.id for r in loaded] == ["good"]
        assert sorted((e["session_id"], e["error"]) for e in logs) == [
            ("bad-date", "ValueError"),
            ("naive", "NaiveDatetime"),
        ]
        assert all(e["event"] == "codex_session_row_skipped" for e in logs)
        assert "SEKRET" not in repr(logs)
    finally:
        db.close()


def test_table_failure_is_logged_and_the_module_still_builds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(self: CodexSessionStore) -> None:
        raise sqlite3.OperationalError("disk I/O error: /sekret/sciezka")

    monkeypatch.setattr(CodexSessionStore, "create", broken)
    with structlog.testing.capture_logs() as logs:
        daemon = make_daemon(
            NO_BUS, tmp_path / "state.db", codex=CodexConfig(codex_command=fake_codex_command())
        )
    try:
        assert [s.topic for s in daemon.module("codex").sources] == [
            "codex_sessions",
            "codex_usage",
        ]
        failed = [e for e in logs if e["event"] == "codex_session_table_failed"]
        assert failed == [
            {
                "event": "codex_session_table_failed",
                "log_level": "warning",
                "error": "OperationalError",
            }
        ]
        assert "sekret" not in repr(logs)
    finally:
        daemon.db.close()
