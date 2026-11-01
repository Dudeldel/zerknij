"""`codex_sessions` source: publishing, events, persistence, both expiries, SQLite failures and
statuses from the Codex daemon."""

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
from tests.helpers.fake_codex_daemon import FakeCodexDaemon, short_codex_home
from tests.helpers.wait import wait_until
from zerknij.core.db import Database
from zerknij.core.events import EventBus, EventSubscription
from zerknij.core.store import StateStore
from zerknij.core.supervisor import Supervisor
from zerknij.core.topics import TopicStatus
from zerknij.modules.codex.sessions import PRUNE_PERIOD_S, CodexSessionsSource
from zerknij.modules.codex.sessions_logic import CodexHook, ThreadStatus
from zerknij.modules.codex.store import CodexSessionRow, CodexSessionStore

TOPIC = "codex_sessions"


@dataclass
class Rig:
    clock: FakeClock
    db: Database
    table: CodexSessionStore
    store: StateStore
    events: EventBus
    supervisor: Supervisor
    source: CodexSessionsSource

    def sessions(self) -> list[dict[str, Any]]:
        state = self.store.get(TOPIC)
        assert state is not None and state.data is not None
        return state.data["sessions"]

    def ids(self) -> list[str]:
        return [item["id"] for item in self.sessions()]


def table(db: Database) -> CodexSessionStore:
    """The module's table on `db`, created as the module's build does."""
    sessions = CodexSessionStore(db.connection)
    sessions.create()
    return sessions


def build(
    clock: FakeClock | None = None,
    db: Database | None = None,
    *,
    max_items: int = 20,
    prune_period_s: float = 3600.0,
    daemon_socket: Path | None = None,
) -> Rig:
    clock = clock or FakeClock()
    db = db or Database(None)
    sessions = table(db)
    store = StateStore(db, clock)
    events = EventBus(clock)
    supervisor = Supervisor(store, events, clock)
    source = CodexSessionsSource(
        store,
        events,
        sessions,
        clock,
        max_items=max_items,
        prune_period_s=prune_period_s,
        daemon_socket=daemon_socket,
        client_version="1.2.3",
    )
    supervisor.add(source)
    return Rig(clock, db, sessions, store, events, supervisor, source)


def hook(event: str, session_id: str = "s1", cwd: str | None = "/w/repo") -> CodexHook:
    return CodexHook(event=event, session_id=session_id, cwd=cwd)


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


def test_prune_period() -> None:
    assert PRUNE_PERIOD_S == 60.0
    assert CodexSessionsSource.topic == TOPIC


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
    assert [(e.kind, e.data) for e in drain(subscription)] == [
        ("codex.finished", {"session_id": "s1", "project": "repo"})
    ]


async def test_needs_input_once_for_repeated_permission_requests() -> None:
    rig = build()
    subscription = rig.events.subscribe()
    rig.source.handle_hook(hook("PermissionRequest"))
    rig.source.handle_hook(hook("PermissionRequest"))
    assert [(e.kind, e.data) for e in drain(subscription)] == [
        ("codex.needs_input", {"session_id": "s1", "project": "repo"})
    ]


async def test_created_done_emits_nothing() -> None:
    rig = build()
    subscription = rig.events.subscribe()
    rig.source.handle_hook(hook("Stop"))
    assert [item["state"] for item in rig.sessions()] == ["done"]
    assert drain(subscription) == []


async def test_session_end_removes_the_session_from_the_topic() -> None:
    rig = build()
    rig.source.handle_hook(hook("UserPromptSubmit"))
    rig.source.handle_hook(hook("SessionEnd"))
    assert rig.sessions() == []


async def test_ignored_hook_publishes_nothing() -> None:
    rig = build()
    rig.source.handle_hook(hook("PreToolUse"))
    state = rig.store.get(TOPIC)
    assert state is None or state.data is None


async def test_topic_is_sorted_by_last_event_and_trimmed() -> None:
    rig = build(max_items=20)
    for index in range(25):
        rig.source.handle_hook(hook("UserPromptSubmit", session_id=f"s{index:02d}"))
        rig.clock.advance(1)
    assert rig.ids() == [f"s{index:02d}" for index in range(24, 4, -1)]


async def test_ties_are_ordered_by_id_ascending() -> None:
    rig = build()
    for session_id in ("b", "c", "a"):
        rig.source.handle_hook(hook("UserPromptSubmit", session_id=session_id))
    assert rig.ids() == ["a", "b", "c"]


async def test_items_have_exactly_four_fields() -> None:
    rig = build()
    rig.source.handle_hook(hook("UserPromptSubmit"))
    assert set(rig.sessions()[0]) == {"id", "project", "state", "since"}


# --- persistence ------------------------------------------------------------------------------


async def test_sessions_survive_a_new_source_on_the_same_database(
    tmp_path: Path, started: list[Rig]
) -> None:
    path = tmp_path / "state.db"
    clock = FakeClock()
    db_a = Database(path)
    rig_a = build(clock, db_a)
    rig_a.source.handle_hook(hook("UserPromptSubmit", session_id="a"))
    clock.advance(5)
    rig_a.source.handle_hook(hook("PermissionRequest", session_id="b"))
    expected = rig_a.sessions()
    db_a.close()

    db_b = Database(path)
    rig_b = build(clock, db_b)
    await run(rig_b, started)
    assert rig_b.sessions() == expected
    db_b.close()


async def test_rows_carry_no_cwd_and_the_hook_state(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    rig = build(db=db)
    rig.source.handle_hook(hook("UserPromptSubmit"))
    [stored] = table(db).load()
    assert stored == CodexSessionRow(
        "s1", "repo", "working", rig.clock.now(), rig.clock.now(), daemon_flag=False
    )
    assert b"/w/repo" not in (tmp_path / "state.db").read_bytes()
    db.close()


async def test_session_end_deletes_the_row(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    rig = build(db=db)
    rig.source.handle_hook(hook("UserPromptSubmit"))
    rig.source.handle_hook(hook("SessionEnd"))
    assert table(db).load() == []
    db.close()


async def test_hook_clears_a_loaded_daemon_flag(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    clock = FakeClock()
    now = clock.now()
    table(db).upsert(CodexSessionRow("s1", "repo", "waiting_input", now, now, daemon_flag=True))
    rig = build(clock, db)
    rig.source.handle_hook(hook("PostToolUse"))
    [stored] = table(db).load()
    assert (stored.state, stored.daemon_flag) == ("working", False)
    db.close()


# --- expiry (decision 8) ----------------------------------------------------------------------

# (hook that sets the state, seconds the session survives without events)
LIFETIMES = [
    ("SessionStart", 30 * 60),
    ("Stop", 30 * 60),
    ("Interrupt", 30 * 60),
    ("UserPromptSubmit", 12 * 3600),
    ("PermissionRequest", 12 * 3600),
]


@pytest.mark.parametrize(("event", "lifetime_s"), LIFETIMES)
async def test_session_expires_on_the_next_pass(
    event: str, lifetime_s: int, started: list[Rig]
) -> None:
    clock = FakeClock()
    db = Database(None)
    rig = build(clock, db, prune_period_s=0.01)
    await run(rig, started)
    rig.source.handle_hook(hook(event))
    clock.advance(lifetime_s - 1)
    await asyncio.sleep(0.05)  # several cleanup passes
    assert rig.ids() == ["s1"]
    clock.advance(1)
    await wait_until(lambda: rig.sessions() == [])
    assert table(db).load() == []


async def test_an_event_restarts_the_idle_expiry() -> None:
    clock = FakeClock()
    rig = build(clock)
    rig.source.handle_hook(hook("Stop", session_id="a"))
    clock.advance(29 * 60)
    rig.source.handle_hook(hook("Stop", session_id="a"))
    clock.advance(29 * 60)
    rig.source.handle_hook(hook("SessionStart", session_id="b"))  # a hook also prunes
    assert sorted(rig.ids()) == ["a", "b"]


async def test_expired_rows_are_pruned_on_run_start(tmp_path: Path, started: list[Rig]) -> None:
    clock = FakeClock()
    db = Database(tmp_path / "state.db")
    now = clock.now()
    rows = [
        ("idle-old", "idle", timedelta(minutes=30)),
        ("done-old", "done", timedelta(minutes=30)),
        ("done-fresh", "done", timedelta(minutes=29, seconds=59)),
        ("working-old", "working", timedelta(hours=12)),
        ("waiting-fresh", "waiting_input", timedelta(hours=11, minutes=59, seconds=59)),
    ]
    for session_id, state, age in rows:
        table(db).upsert(CodexSessionRow(session_id, "r", state, now - age, now - age))
    rig = build(clock, db)
    await run(rig, started)
    assert rig.ids() == ["done-fresh", "waiting-fresh"]
    assert sorted(row.id for row in table(db).load()) == ["done-fresh", "waiting-fresh"]
    db.close()


@pytest.mark.parametrize(
    ("event", "age_s"),
    [("UserPromptSubmit", 12 * 3600), ("SessionStart", 30 * 60)],
    ids=["working-past-stale-after", "idle-past-idle-expiry"],
)
async def test_hook_for_an_expired_session_starts_a_new_one(event: str, age_s: int) -> None:
    """The expired session is pruned before the hook, so the hook sees an unknown session: no
    `codex.finished`, a fresh `since` and no project carried over (the hook has no `cwd`).
    """
    clock = FakeClock()
    rig = build(clock)
    rig.source.handle_hook(hook(event))
    clock.advance(age_s)
    subscription = rig.events.subscribe()
    rig.source.handle_hook(hook("Stop", cwd=None))
    assert rig.sessions() == [
        {"id": "s1", "project": "", "state": "done", "since": clock.now().isoformat()}
    ]
    assert drain(subscription) == []


async def test_hook_prunes_other_expired_sessions() -> None:
    clock = FakeClock()
    rig = build(clock)
    rig.source.handle_hook(hook("SessionStart", session_id="idle"))
    rig.source.handle_hook(hook("UserPromptSubmit", session_id="working"))
    clock.advance(30 * 60)
    rig.source.handle_hook(hook("UserPromptSubmit", session_id="new"))
    assert rig.ids() == ["new", "working"]


# --- SQLite failures --------------------------------------------------------------------------


async def test_persist_failure_does_not_stop_state_or_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = build()
    subscription = rig.events.subscribe()

    def broken(row: CodexSessionRow) -> None:
        raise sqlite3.OperationalError("database is locked: /sekret/sciezka")

    monkeypatch.setattr(rig.table, "upsert", broken)
    with structlog.testing.capture_logs() as logs:
        rig.source.handle_hook(hook("UserPromptSubmit"))
        rig.source.handle_hook(hook("Stop"))
    assert [item["state"] for item in rig.sessions()] == ["done"]
    assert [e.kind for e in drain(subscription)] == ["codex.finished"]
    failed = [entry for entry in logs if entry["event"] == "codex_session_persist_failed"]
    assert (
        failed
        == [
            {
                "event": "codex_session_persist_failed",
                "log_level": "warning",
                "error": "OperationalError",
            }
        ]
        * 2
    )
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
    assert any(entry["event"] == "codex_session_persist_failed" for entry in logs)


async def test_load_failure_starts_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(self: CodexSessionStore) -> list[CodexSessionRow]:
        raise sqlite3.OperationalError("no such table: /sekret")

    monkeypatch.setattr(CodexSessionStore, "load", broken)
    with structlog.testing.capture_logs() as logs:
        rig = build()
    rig.source.handle_hook(hook("UserPromptSubmit"))
    assert rig.ids() == ["s1"]
    assert [e for e in logs if e["event"] == "codex_session_load_failed"] == [
        {"event": "codex_session_load_failed", "log_level": "warning", "error": "OperationalError"}
    ]
    assert "sekret" not in repr(logs)


async def test_unreadable_rows_are_skipped(tmp_path: Path, started: list[Rig]) -> None:
    clock = FakeClock()
    db = Database(tmp_path / "state.db")
    now = clock.now()
    table(db).upsert(CodexSessionRow("good", "r", "working", now, now))
    table(db).upsert(CodexSessionRow("bad-state", "r", "SEKRET", now, now))
    db.connection.execute(
        "INSERT INTO codex_sessions VALUES ('bad-date', 'r', 'idle', 'x', 'x', 0)"
    )
    db.connection.commit()
    with structlog.testing.capture_logs() as logs:
        rig = build(clock, db)
        await run(rig, started)
    assert rig.ids() == ["good"]
    skipped = [e for e in logs if e["event"] == "codex_session_row_skipped"]
    assert {e["session_id"] for e in skipped} == {"bad-state", "bad-date"}
    assert all(set(e) == {"event", "log_level", "session_id", "error"} for e in skipped)
    assert "SEKRET" not in repr(logs)
    db.close()


# --- statuses from the Codex daemon (task D4) ---------------------------------------------------

WAITING = ThreadStatus("active", frozenset({"waitingOnUserInput"}))
ACTIVE = ThreadStatus("active", frozenset())


def kinds(subscription: EventSubscription) -> list[str]:
    return [event.kind for event in drain(subscription)]


def states(rig: Rig) -> dict[str, str]:
    return {item["id"]: item["state"] for item in rig.sessions()}


async def test_needs_input_once_permission_then_flag() -> None:
    rig = build()
    subscription = rig.events.subscribe()
    rig.source.handle_hook(hook("UserPromptSubmit"))
    rig.source.handle_hook(hook("PermissionRequest"))
    rig.source.handle_thread_status("s1", ThreadStatus("active", frozenset({"waitingOnApproval"})))
    assert states(rig) == {"s1": "waiting_input"}
    assert kinds(subscription) == ["codex.needs_input"]


async def test_needs_input_once_flag_then_permission() -> None:
    rig = build()
    subscription = rig.events.subscribe()
    rig.source.handle_hook(hook("UserPromptSubmit"))
    rig.source.handle_thread_status("s1", WAITING)
    rig.source.handle_hook(hook("PermissionRequest"))
    assert states(rig) == {"s1": "waiting_input"}
    events = drain(subscription)
    assert [(e.kind, e.data) for e in events] == [
        ("codex.needs_input", {"session_id": "s1", "project": "repo"})
    ]


async def test_flag_clears_to_working(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    rig = build(db=db)
    rig.source.handle_hook(hook("UserPromptSubmit"))
    rig.clock.advance(5)
    rig.source.handle_thread_status("s1", WAITING)
    [stored] = table(db).load()
    assert (stored.state, stored.daemon_flag) == ("waiting_input", True)
    rig.clock.advance(5)
    rig.source.handle_thread_status("s1", ACTIVE)
    assert rig.sessions() == [
        {"id": "s1", "project": "repo", "state": "working", "since": rig.clock.now().isoformat()}
    ]
    [stored] = table(db).load()
    assert (stored.state, stored.daemon_flag) == ("working", False)
    db.close()


async def test_status_for_an_unknown_thread_is_ignored() -> None:
    rig = build()
    subscription = rig.events.subscribe()
    rig.source.handle_thread_status("helper-thread", WAITING)
    rig.source.handle_thread_closed("helper-thread")
    state = rig.store.get(TOPIC)
    assert state is None or state.data is None
    assert drain(subscription) == []
    assert rig.table.load() == []


async def test_status_for_an_expired_session_is_ignored() -> None:
    rig = build()
    subscription = rig.events.subscribe()
    rig.source.handle_hook(hook("Stop"))
    rig.clock.advance(30 * 60)
    rig.source.handle_thread_status("s1", WAITING)
    assert rig.sessions() == []
    assert drain(subscription) == []


async def test_thread_closed_removes_the_session(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    rig = build(db=db)
    rig.source.handle_hook(hook("UserPromptSubmit", session_id="a"))
    rig.source.handle_hook(hook("UserPromptSubmit", session_id="b"))
    rig.source.handle_thread_closed("a")
    assert rig.ids() == ["b"]
    assert [row.id for row in table(db).load()] == ["b"]
    db.close()


async def test_lost_connection_returns_flagged_sessions_to_working(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = Database(tmp_path / "state.db")
    rig = build(db=db)
    rig.source.handle_hook(hook("UserPromptSubmit", session_id="flagged"))
    rig.source.handle_thread_status("flagged", WAITING)
    rig.source.handle_hook(hook("PermissionRequest", session_id="hooked"))
    rig.source.handle_hook(hook("Stop", session_id="done"))
    publishes: list[str] = []
    original = rig.store.publish

    def counting(name: str, data: Any) -> None:
        publishes.append(name)
        original(name, data)

    monkeypatch.setattr(rig.store, "publish", counting)
    subscription = rig.events.subscribe()
    rig.clock.advance(7)
    rig.source.daemon_lost()
    assert states(rig) == {"flagged": "working", "hooked": "waiting_input", "done": "done"}
    assert publishes == [TOPIC]
    assert drain(subscription) == []
    flags = {row.id: (row.state, row.daemon_flag) for row in table(db).load()}
    assert flags["flagged"] == ("working", False)
    [flagged] = [item for item in rig.sessions() if item["id"] == "flagged"]
    assert flagged["since"] == rig.clock.now().isoformat()

    rig.source.daemon_lost()  # nothing flagged any more: no publish
    assert publishes == [TOPIC]
    db.close()


async def test_flag_on_load_returns_to_working(tmp_path: Path, started: list[Rig]) -> None:
    db = Database(tmp_path / "state.db")
    clock = FakeClock()
    earlier = clock.now() - timedelta(minutes=5)
    table(db).upsert(
        CodexSessionRow("s1", "repo", "waiting_input", earlier, earlier, daemon_flag=True)
    )
    table(db).upsert(CodexSessionRow("s2", "repo", "waiting_input", earlier, earlier))
    rig = build(clock, db)
    await run(rig, started)
    assert states(rig) == {"s1": "working", "s2": "waiting_input"}
    rows = {row.id: (row.state, row.daemon_flag) for row in table(db).load()}
    assert rows == {"s1": ("working", False), "s2": ("waiting_input", False)}
    db.close()


@pytest.mark.linux_only  # a Unix socket; no watcher on Windows (W15, LX2)
async def test_watcher_feeds_the_source(started: list[Rig]) -> None:
    with short_codex_home() as home:
        async with FakeCodexDaemon(home) as fake:
            rig = build(daemon_socket=fake.socket)
            subscription = rig.events.subscribe()
            await run(rig, started)
            await fake.wait_connected()
            rig.source.handle_hook(hook("UserPromptSubmit"))
            await fake.status("s1", "active", ["waitingOnUserInput"])
            await wait_until(lambda: states(rig) == {"s1": "waiting_input"})
            await fake.status("s1", "active", ["waitingOnApproval"])
            await fake.status("s1", "active", [])
            await wait_until(lambda: states(rig) == {"s1": "working"})
            assert kinds(subscription) == ["codex.needs_input"]
            await fake.status("s1", "active", ["waitingOnUserInput"])
            await wait_until(lambda: states(rig) == {"s1": "waiting_input"})
            await fake.stop()
            await wait_until(lambda: states(rig) == {"s1": "working"})


@pytest.mark.linux_only  # a Unix socket
async def test_watcher_failure_never_errors_the_topic(started: list[Rig]) -> None:
    with short_codex_home() as home:
        async with FakeCodexDaemon(home) as fake:
            rig = build(daemon_socket=fake.socket)
            await run(rig, started)
            await fake.wait_connected()
            await fake.send_text("{nie json")
            await fake.send({"id": 1, "method": "item/tool/requestUserInput"})
            fake.drop(partial_frame=True)
            await wait_until(lambda: fake.connections == 1 and fake.closed_connections == 1)
            await fake.stop()
            await asyncio.sleep(0.05)
            assert _ok(rig)
            rig.source.handle_hook(hook("UserPromptSubmit"))
            assert states(rig) == {"s1": "working"}
