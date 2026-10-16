import asyncio
import sqlite3
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import structlog

from tests.helpers.clock import FakeClock
from tests.helpers.wait import wait_until
from zerknij.core.db import Database
from zerknij.core.events import EventBus, EventSubscription
from zerknij.core.store import StateStore
from zerknij.core.supervisor import Supervisor
from zerknij.core.topics import TopicStatus
from zerknij.modules.claude.sessions import ClaudeSessionsSource, project_name
from zerknij.modules.claude.sessions_logic import ClaudeHook
from zerknij.modules.claude.store import ClaudeSessionRow, ClaudeSessionStore

TOPIC = "claude_sessions"


@dataclass
class Rig:
    clock: FakeClock
    db: Database
    table: ClaudeSessionStore
    store: StateStore
    events: EventBus
    supervisor: Supervisor
    source: ClaudeSessionsSource

    def sessions(self) -> list[dict[str, Any]]:
        state = self.store.get(TOPIC)
        assert state is not None and state.data is not None
        return state.data["sessions"]


def table(db: Database) -> ClaudeSessionStore:
    """The module's table on `db`, created as the module's build does."""
    sessions = ClaudeSessionStore(db.connection)
    sessions.create()
    return sessions


def build(
    clock: FakeClock | None = None,
    db: Database | None = None,
    *,
    max_items: int = 20,
    prune_period_s: float = 3600.0,
) -> Rig:
    clock = clock or FakeClock()
    db = db or Database(None)
    sessions = table(db)
    store = StateStore(db, clock)
    events = EventBus(clock)
    supervisor = Supervisor(store, events, clock)
    source = ClaudeSessionsSource(
        store, events, sessions, clock, max_items=max_items, prune_period_s=prune_period_s
    )
    supervisor.add(source)
    return Rig(clock, db, sessions, store, events, supervisor, source)


def hook(event: str, session_id: str = "s1", **extra: Any) -> ClaudeHook:
    return ClaudeHook(event=event, session_id=session_id, cwd="/w/repo", **extra)


@pytest.fixture
async def started() -> AsyncIterator[list[Rig]]:
    rigs: list[Rig] = []
    yield rigs
    for rig in rigs:
        await rig.supervisor.stop()


async def run(rig: Rig, started: list[Rig]) -> None:
    started.append(rig)
    rig.supervisor.start()
    await wait_until(lambda: _ok(rig))


def _ok(rig: Rig) -> bool:
    state = rig.store.get(TOPIC)
    return state is not None and state.status == TopicStatus.OK


def drain(subscription: EventSubscription) -> list[Any]:
    queue = subscription._queue
    out = []
    while not queue.empty():
        out.append(queue.get_nowait())
    return out


# --- project_name -----------------------------------------------------------------------------


def test_project_name_git_directory(tmp_path: Path) -> None:
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "repo" / "src" / "a").mkdir(parents=True)
    assert project_name(str(tmp_path / "repo" / "src" / "a")) == "repo"


def test_project_name_git_file_for_worktree(tmp_path: Path) -> None:
    (tmp_path / "wt" / "sub").mkdir(parents=True)
    (tmp_path / "wt" / ".git").write_text("gitdir: /gdzies\n")
    assert project_name(str(tmp_path / "wt" / "sub")) == "wt"


def test_project_name_nearest_repo_wins(tmp_path: Path) -> None:
    (tmp_path / "outer" / ".git").mkdir(parents=True)
    (tmp_path / "outer" / "inner" / ".git").mkdir(parents=True)
    (tmp_path / "outer" / "inner" / "src").mkdir()
    assert project_name(str(tmp_path / "outer" / "inner" / "src")) == "inner"


def test_project_name_without_git_is_last_component(tmp_path: Path) -> None:
    (tmp_path / "plain" / "x").mkdir(parents=True)
    assert project_name(str(tmp_path / "plain" / "x")) == "x"


@pytest.mark.parametrize(
    ("cwd", "expected"),
    [("/nie/ma/takiego", "takiego"), ("/a/b/", "b"), ("/", "/"), ("foo/bar", "bar")],
)
def test_project_name_fallbacks(cwd: str, expected: str) -> None:
    assert project_name(cwd) == expected


def test_project_name_unreadable_directory_does_not_raise(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    (locked / "inside").mkdir(parents=True)
    locked.chmod(0)
    try:
        assert project_name(str(locked / "inside")) == "inside"
    finally:
        locked.chmod(0o700)


# --- hooks, publishing and events -------------------------------------------------------------


async def test_hook_publishes_the_topic_at_once() -> None:
    rig = build()
    rig.source.handle_hook(hook("UserPromptSubmit"))
    state = rig.store.get(TOPIC)
    assert state is not None and state.status == TopicStatus.OK
    assert rig.sessions() == [
        {
            "id": "s1",
            "project": "repo",
            "cwd": "/w/repo",
            "state": "working",
            "since": rig.clock.now().isoformat(),
        }
    ]


async def test_stop_emits_finished_before_handle_hook_returns() -> None:
    rig = build()
    subscription = rig.events.subscribe()
    rig.source.handle_hook(hook("UserPromptSubmit"))
    assert drain(subscription) == []
    rig.source.handle_hook(hook("Stop"))
    events = drain(subscription)
    assert [(e.kind, e.data) for e in events] == [
        ("claude.finished", {"session_id": "s1", "project": "repo"})
    ]


async def test_needs_input_event_has_exactly_two_keys() -> None:
    rig = build()
    subscription = rig.events.subscribe()
    rig.source.handle_hook(hook("Notification", notification_type="permission_prompt"))
    (event,) = drain(subscription)
    assert event.kind == "claude.needs_input"
    assert event.data == {"session_id": "s1", "project": "repo"}


async def test_session_end_removes_the_session_from_topic() -> None:
    rig = build()
    rig.source.handle_hook(hook("UserPromptSubmit"))
    rig.source.handle_hook(hook("SessionEnd"))
    assert rig.sessions() == []


async def test_topic_is_sorted_by_last_event_and_capped() -> None:
    rig = build(max_items=20)
    for index in range(25):
        rig.source.handle_hook(hook("UserPromptSubmit", session_id=f"s{index:02d}"))
        rig.clock.advance(1)
    ids = [item["id"] for item in rig.sessions()]
    assert ids == [f"s{index:02d}" for index in range(24, 4, -1)]


async def test_ties_are_ordered_by_id_ascending() -> None:
    rig = build()
    for session_id in ("b", "c", "a"):
        rig.source.handle_hook(hook("UserPromptSubmit", session_id=session_id))
    assert [item["id"] for item in rig.sessions()] == ["a", "b", "c"]


async def test_topic_has_no_last_event_at() -> None:
    rig = build()
    rig.source.handle_hook(hook("UserPromptSubmit"))
    assert "last_event_at" not in rig.sessions()[0]


# --- persistence ------------------------------------------------------------------------------


async def test_sessions_survive_a_restart(tmp_path: Path, started: list[Rig]) -> None:
    path = tmp_path / "state.db"
    clock = FakeClock()
    db_a = Database(path)
    rig_a = build(clock, db_a)
    rig_a.source.handle_hook(hook("UserPromptSubmit", session_id="a"))
    clock.advance(5)
    rig_a.source.handle_hook(
        hook("Notification", session_id="b", notification_type="permission_prompt")
    )
    expected = rig_a.sessions()
    db_a.close()

    db_b = Database(path)
    rig_b = build(clock, db_b)
    await run(rig_b, started)
    assert rig_b.sessions() == expected
    db_b.close()


async def test_session_end_deletes_the_row(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    rig = build(db=db)
    rig.source.handle_hook(hook("UserPromptSubmit"))
    assert [row.id for row in table(db).load()] == ["s1"]
    rig.source.handle_hook(hook("SessionEnd"))
    assert table(db).load() == []
    db.close()


# --- cleanup ----------------------------------------------------------------------------------


async def test_stale_session_is_pruned_on_the_next_pass(started: list[Rig]) -> None:
    clock = FakeClock()
    db = Database(None)
    rig = build(clock, db, prune_period_s=0.01)
    await run(rig, started)
    rig.source.handle_hook(hook("UserPromptSubmit"))
    clock.advance(12 * 3600 - 1)
    await asyncio.sleep(0.05)  # several cleanup passes
    assert [item["id"] for item in rig.sessions()] == ["s1"]
    clock.advance(1)
    await wait_until(lambda: rig.sessions() == [])
    assert table(db).load() == []


async def test_stale_session_is_pruned_on_run_start(tmp_path: Path, started: list[Rig]) -> None:
    clock = FakeClock()
    db = Database(tmp_path / "state.db")
    old = clock.now() - timedelta(hours=12)
    fresh = clock.now() - timedelta(hours=11, minutes=59, seconds=59)
    for session_id, moment in (("old", old), ("fresh", fresh)):
        table(db).upsert(ClaudeSessionRow(session_id, "/w/r", "r", "idle", moment, moment))
    rig = build(clock, db)
    await run(rig, started)
    assert [item["id"] for item in rig.sessions()] == ["fresh"]
    assert [row.id for row in table(db).load()] == ["fresh"]
    db.close()


async def test_hook_prunes_other_stale_sessions() -> None:
    clock = FakeClock()
    rig = build(clock)
    rig.source.handle_hook(hook("UserPromptSubmit", session_id="old"))
    clock.advance(12 * 3600)
    rig.source.handle_hook(hook("UserPromptSubmit", session_id="new"))
    assert [item["id"] for item in rig.sessions()] == ["new"]


# --- SQLite failures --------------------------------------------------------------------------


async def test_persist_failure_does_not_stop_state_or_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = build()
    subscription = rig.events.subscribe()

    def broken(row: ClaudeSessionRow) -> None:
        raise sqlite3.OperationalError("database is locked: /sekret/sciezka")

    monkeypatch.setattr(rig.table, "upsert", broken)
    with structlog.testing.capture_logs() as logs:
        rig.source.handle_hook(hook("UserPromptSubmit"))
        rig.source.handle_hook(hook("Stop"))
    assert [item["state"] for item in rig.sessions()] == ["done"]
    assert [e.kind for e in drain(subscription)] == ["claude.finished"]
    failed = [entry for entry in logs if entry["event"] == "claude_session_persist_failed"]
    assert len(failed) == 2
    assert "sekret" not in repr(logs)


async def test_delete_failure_is_logged_too(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = build()
    rig.source.handle_hook(hook("UserPromptSubmit"))

    def broken(session_id: str) -> None:
        raise sqlite3.OperationalError("x")

    monkeypatch.setattr(rig.table, "delete", broken)
    with structlog.testing.capture_logs() as logs:
        rig.source.handle_hook(hook("SessionEnd"))
    assert rig.sessions() == []
    assert any(entry["event"] == "claude_session_persist_failed" for entry in logs)


async def test_unreadable_rows_are_skipped(tmp_path: Path, started: list[Rig]) -> None:
    clock = FakeClock()
    db = Database(tmp_path / "state.db")
    now = clock.now()
    table(db).upsert(ClaudeSessionRow("good", "/w/r", "r", "working", now, now))
    table(db).upsert(ClaudeSessionRow("bad-state", "/w/r", "r", "foo", now, now))
    db.connection.execute(
        "INSERT INTO claude_sessions VALUES ('bad-date', '/w/r', 'r', 'idle', 'x', 'x')"
    )
    db.connection.commit()
    with structlog.testing.capture_logs() as logs:
        rig = build(clock, db)
        await run(rig, started)
    assert [item["id"] for item in rig.sessions()] == ["good"]
    skipped = [e for e in logs if e["event"] == "claude_session_row_skipped"]
    assert len(skipped) >= 1
    assert all(set(e) <= {"event", "log_level", "session_id", "error"} for e in skipped)
    db.close()
