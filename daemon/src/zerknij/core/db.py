"""Trwały stan daemona w SQLite: ostatni dobry stan tematów i zbiory widzianych ID.

Baza to pamięć podręczna, więc jej uszkodzenie nie może zatrzymać daemona: uszkodzony plik jest
odkładany obok (`state.db.corrupt-<czas>`) i zakładany od nowa, a nieczytelny wiersz tematu
pomijany.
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

# Kody SQLite oznaczające uszkodzony plik. Przy innych błędach (blokada, uprawnienia, dysk) plik
# zostaje na miejscu: to nie jest uszkodzenie, a odłożenie zgubiłoby dobre dane.
_CORRUPTION_CODES = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})


class ClaudeSessionRow(NamedTuple):
    """Wiersz sesji Claude Code (spec §7.12). `state` to surowy napis, walidowany przez źródło."""

    id: str
    cwd: str
    project: str
    state: str
    since: datetime
    last_event_at: datetime


class _CorruptFileError(sqlite3.DatabaseError):
    """`PRAGMA quick_check` znalazł uszkodzenie, którego samo otwarcie pliku nie zgłasza."""


def _is_corruption(exc: sqlite3.DatabaseError) -> bool:
    if isinstance(exc, _CorruptFileError):
        return True
    # Błędy zgłaszane przez sam moduł (np. zamknięta baza) nie mają kodu SQLite.
    return (getattr(exc, "sqlite_errorcode", 0) & 0xFF) in _CORRUPTION_CODES


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)
    conn.commit()


def _open_file(path: Path) -> sqlite3.Connection:
    # Plik z uprawnieniami 0600 od początku; chmod naprawia plik istniejący z innymi.
    os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
    os.chmod(path, 0o600)
    # Zapisuje tylko ten proces, więc krótki timeout nie blokuje pętli zdarzeń.
    conn = sqlite3.connect(str(path), timeout=0.1)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        # NORMAL w trybie WAL jest spójny po awarii; FULL kosztowałby fsync przy każdym commit.
        conn.execute("PRAGMA synchronous=NORMAL")
        # Uszkodzona strona nie daje błędu przy otwarciu, dopiero przy zapisie albo odczycie.
        problems = [row[0] for row in conn.execute("PRAGMA quick_check")]
        if problems != ["ok"]:
            raise _CorruptFileError(problems[0])
        _create_schema(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _move_aside(path: Path) -> Path:
    """Przenosi uszkodzony plik obok, do wglądu; zwraca jego nową ścieżkę.

    Pliki -wal i -shm usuwa już zamknięcie połączenia, a ich pozostałość przy nowym, pustym pliku
    SQLite pomija.
    """
    target = path.with_name(f"{path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
    os.replace(path, target)
    return target


class Database:
    def __init__(self, path: Path | None) -> None:
        """`path=None` otwiera bazę w pamięci (testy).

        Uszkodzony plik jest odkładany obok i zakładany od nowa. Inne błędy otwarcia przechodzą
        do wołającego.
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
        """Zapisane tematy. Nieczytelny wiersz jest pomijany z wpisem w logu (bez treści)."""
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
        """Zapisane sesje. Wiersz z nieczytelną datą jest pomijany z wpisem w logu (tylko `id`)."""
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
                # Czas bez strefy nie da się porównać z zegarem daemona.
                log.warning(
                    "claude_session_row_skipped", session_id=session_id, error="NaiveDatetime"
                )
                continue
            rows.append(
                ClaudeSessionRow(session_id, cwd, project, state, parsed_since, parsed_last)
            )
        return rows
