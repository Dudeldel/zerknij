import asyncio
import contextlib
import os
import sqlite3
import stat
from pathlib import Path

import pytest

from tests.helpers.clock import FakeClock
from tests.helpers.sources import Value
from zerknij.core.db import Database
from zerknij.core.store import NOT_YET_READ, RESTORED, StateStore
from zerknij.core.topics import ErrorKind, TopicStatus


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store(clock: FakeClock) -> StateStore:
    store = StateStore(Database(None), clock)
    store.register("weather")
    return store


def test_registered_topic_starts_as_error(store: StateStore) -> None:
    state = store.get("weather")
    assert state is not None
    assert state.status == TopicStatus.ERROR
    assert state.error is not None and state.error.message == NOT_YET_READ
    assert state.data is None


def test_register_twice_raises(store: StateStore) -> None:
    with pytest.raises(ValueError, match="weather"):
        store.register("weather")


def test_publish_sets_ok(store: StateStore, clock: FakeClock) -> None:
    store.publish("weather", Value(n=15))
    state = store.get("weather")
    assert state is not None
    assert state.status == TopicStatus.OK
    assert state.data == {"n": 15}
    assert state.updated_at == clock.now()
    assert state.error is None


def test_failure_after_data_is_stale_and_keeps_since(store: StateStore, clock: FakeClock) -> None:
    store.publish("weather", Value(n=15))
    published_at = clock.now()
    clock.advance(60)
    store.fail("weather", ErrorKind.NETWORK, "Open-Meteo: HTTP 503")
    first_failure = clock.now()
    clock.advance(60)
    store.fail("weather", ErrorKind.NETWORK, "Open-Meteo: HTTP 503")
    state = store.get("weather")
    assert state is not None
    assert state.status == TopicStatus.STALE
    assert state.data == {"n": 15}
    assert state.updated_at == published_at
    assert state.error is not None
    assert state.error.kind == ErrorKind.NETWORK
    assert state.error.since == first_failure


def test_failure_without_data_is_error(store: StateStore) -> None:
    store.fail("weather", ErrorKind.AUTH, "HTTP 401")
    state = store.get("weather")
    assert state is not None
    assert state.status == TopicStatus.ERROR
    assert state.error is not None and state.error.kind == ErrorKind.AUTH


async def test_subscription_coalesces_and_skips_identical(store: StateStore) -> None:
    subscription = store.subscribe()
    store.publish("weather", Value(n=1))
    store.publish("weather", Value(n=2))
    batch = await subscription.next_batch()
    assert list(batch) == ["weather"]
    assert batch["weather"].data == {"n": 2}
    store.publish("weather", Value(n=2))
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(subscription.next_batch(), 0.05)
    subscription.close()
    store.publish("weather", Value(n=3))
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(subscription.next_batch(), 0.05)


def test_restore_marks_previous_data_stale(clock: FakeClock) -> None:
    db = Database(None)
    first = StateStore(db, clock)
    first.register("weather")
    first.publish("weather", Value(n=3))
    second = StateStore(db, clock)
    second.register("weather")
    second.restore()
    state = second.get("weather")
    assert state is not None
    assert state.status == TopicStatus.STALE
    assert state.data == {"n": 3}
    assert state.error is not None and state.error.message == RESTORED


def test_restore_skips_disabled_and_unknown_topics(clock: FakeClock) -> None:
    db = Database(None)
    first = StateStore(db, clock)
    first.register("weather")
    first.register("old")
    first.publish("weather", Value(n=3))
    first.publish("old", Value(n=1))
    second = StateStore(db, clock)
    second.register("weather", disabled_reason="wyłączone")
    second.restore()
    state = second.get("weather")
    assert state is not None and state.status == TopicStatus.DISABLED
    assert second.get("old") is None


async def test_publish_survives_persistence_failure(clock: FakeClock) -> None:
    db = Database(None)
    store = StateStore(db, clock)
    store.register("weather")
    subscription = store.subscribe()
    db.close()
    store.publish("weather", Value(n=7))
    state = store.get("weather")
    assert state is not None
    assert state.status == TopicStatus.OK
    assert state.data == {"n": 7}
    batch = await asyncio.wait_for(subscription.next_batch(), 0.05)
    assert batch["weather"].data == {"n": 7}


@pytest.mark.linux_only  # file modes; Windows: test_private_files_windows.py
def test_file_database_creates_private_directory_and_file(tmp_path: Path) -> None:
    path = tmp_path / "state" / "state.db"
    db = Database(path)
    try:
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    finally:
        db.close()


@pytest.mark.linux_only  # file modes; Windows: test_private_files_windows.py
def test_file_database_fixes_permissions_of_existing_file(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    path.touch()
    os.chmod(path, 0o644)
    db = Database(path)
    try:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    finally:
        db.close()


@pytest.mark.linux_only  # file modes; Windows: test_private_files_windows.py
def test_file_database_wal_files_are_private(tmp_path: Path) -> None:
    path = tmp_path / "state" / "state.db"
    db = Database(path)
    try:
        wal = path.with_name("state.db-wal")
        shm = path.with_name("state.db-shm")
        assert wal.exists()
        assert shm.exists()
        assert stat.S_IMODE(wal.stat().st_mode) == 0o600
        assert stat.S_IMODE(shm.stat().st_mode) == 0o600
    finally:
        db.close()


def test_file_database_survives_reopen(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "state" / "state.db"
    db = Database(path)
    first = StateStore(db, clock)
    first.register("weather")
    first.publish("weather", Value(n=5))
    db.close()
    reopened = Database(path)
    try:
        second = StateStore(reopened, clock)
        second.register("weather")
        second.restore()
        state = second.get("weather")
        assert state is not None
        assert state.status == TopicStatus.STALE
        assert state.data == {"n": 5}
    finally:
        reopened.close()


def test_restore_keeps_stored_updated_at(clock: FakeClock) -> None:
    db = Database(None)
    first = StateStore(db, clock)
    first.register("weather")
    first.publish("weather", Value(n=3))
    published_at = clock.now()
    clock.advance(3600)
    second = StateStore(db, clock)
    second.register("weather")
    second.restore()
    state = second.get("weather")
    assert state is not None
    assert state.updated_at == published_at
    assert state.updated_at != clock.now()


async def test_publish_same_data_after_failure_returns_to_ok_and_notifies(
    store: StateStore,
) -> None:
    store.publish("weather", Value(n=1))
    store.fail("weather", ErrorKind.NETWORK, "HTTP 503")
    subscription = store.subscribe()
    store.publish("weather", Value(n=1))
    batch = await asyncio.wait_for(subscription.next_batch(), 0.05)
    assert batch["weather"].status == TopicStatus.OK
    state = store.get("weather")
    assert state is not None
    assert state.status == TopicStatus.OK
    assert state.error is None


def test_failure_with_different_kind_resets_since(store: StateStore, clock: FakeClock) -> None:
    store.publish("weather", Value(n=15))
    clock.advance(60)
    store.fail("weather", ErrorKind.NETWORK, "HTTP 503")
    clock.advance(60)
    store.fail("weather", ErrorKind.AUTH, "HTTP 401")
    state = store.get("weather")
    assert state is not None
    assert state.error is not None
    assert state.error.kind == ErrorKind.AUTH
    assert state.error.since == clock.now()


async def test_failure_with_new_message_keeps_since_and_notifies(
    store: StateStore, clock: FakeClock
) -> None:
    store.fail("weather", ErrorKind.NETWORK, "HTTP 503")
    first_failure = clock.now()
    clock.advance(60)
    subscription = store.subscribe()
    store.fail("weather", ErrorKind.NETWORK, "HTTP 502")
    batch = await asyncio.wait_for(subscription.next_batch(), 0.05)
    error = batch["weather"].error
    assert error is not None
    assert error.message == "HTTP 502"
    assert error.since == first_failure


def test_restore_skips_unreadable_rows(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "state.db"
    Database(path).close()
    ts = "2026-09-29T10:00:00+02:00"
    rows: list[tuple[str, str, str | bytes]] = [
        ("broken_json", "{nie json", ts),
        ("not_object", "[1, 2]", ts),
        ("too_deep", "[" * 100_000 + "]" * 100_000, ts),
        ("bad_time", '{"n": 1}', "wczoraj"),
        ("blob_time", '{"n": 1}', b"2026"),
        ("weather", '{"n": 4}', ts),
    ]
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.executemany("INSERT INTO topics(name, data, updated_at) VALUES (?, ?, ?)", rows)
        conn.commit()
    db = Database(path)
    try:
        store = StateStore(db, clock)
        for name, _, _ in rows:
            store.register(name)
        store.restore()
        weather = store.get("weather")
        assert weather is not None and weather.status == TopicStatus.STALE
        assert weather.data == {"n": 4}
        for name, _, _ in rows[:-1]:
            state = store.get(name)
            assert state is not None and state.status == TopicStatus.ERROR, name
            assert state.error is not None and state.error.message == NOT_YET_READ
    finally:
        db.close()


def test_restore_survives_unreadable_table(tmp_path: Path, clock: FakeClock) -> None:
    """Failing to read the whole table (foreign schema) does not stop startup: topics get none."""
    path = tmp_path / "state.db"
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE topics (name TEXT)")
        conn.commit()
    db = Database(path)
    try:
        store = StateStore(db, clock)
        store.register("weather")
        store.restore()
        state = store.get("weather")
        assert state is not None and state.status == TopicStatus.ERROR
    finally:
        db.close()


def corrupt_copies(directory: Path) -> list[Path]:
    return list(directory.glob("state.db.corrupt-*"))


@pytest.mark.linux_only  # asserts file modes too
def test_garbage_database_file_is_moved_aside_and_recreated(
    tmp_path: Path, clock: FakeClock
) -> None:
    path = tmp_path / "state" / "state.db"
    path.parent.mkdir(mode=0o700)
    garbage = b"to nie jest baza SQLite " * 100
    path.write_bytes(garbage)
    path.with_name("state.db-wal").write_bytes(b"stary WAL")  # a leftover does not break a new db
    db = Database(path)
    try:
        assert db.load_topics() == {}
        db.save_topic("weather", {"n": 1}, clock.now())
        assert db.load_topics() == {"weather": ({"n": 1}, clock.now())}
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    finally:
        db.close()
    (moved,) = corrupt_copies(path.parent)
    assert moved.read_bytes() == garbage


def test_damaged_page_is_detected_and_moved_aside(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "state.db"
    db = Database(path)
    for n in range(200):
        db.save_topic(f"t{n}", {"n": n}, clock.now())
    db.close()  # checkpoint: all pages in the main file
    page_size = int.from_bytes(path.read_bytes()[16:18], "big")
    with path.open("r+b") as file:
        file.seek(2 * page_size)  # third page: the key index of the `topics` table
        file.write(b"\xff" * 64)
    db = Database(path)
    try:
        assert db.load_topics() == {}
    finally:
        db.close()
    assert len(corrupt_copies(tmp_path)) == 1


def test_locked_database_is_not_moved_aside(tmp_path: Path) -> None:
    """A lock is not corruption: the good file stays in place and the error goes to the caller."""
    path = tmp_path / "state.db"
    with contextlib.closing(sqlite3.connect(path)) as holder:
        holder.execute("CREATE TABLE topics (name TEXT)")
        holder.commit()
        holder.execute("BEGIN EXCLUSIVE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            Database(path)
        holder.rollback()
    assert corrupt_copies(tmp_path) == []


def test_publish_of_volatile_topic_is_not_persisted(clock: FakeClock) -> None:
    db = Database(None)
    store = StateStore(db, clock)
    store.register("system", volatile=True)
    store.register("weather")
    store.publish("system", Value(n=1))
    store.publish("weather", Value(n=2))
    assert set(db.load_topics()) == {"weather"}
    state = store.get("system")
    assert state is not None and state.status == TopicStatus.OK and state.data == {"n": 1}


def test_restore_skips_volatile_topic_with_saved_row(clock: FakeClock) -> None:
    db = Database(None)
    first = StateStore(db, clock)
    first.register("system")  # an earlier run wrote the row
    first.register("weather")
    first.publish("system", Value(n=1))
    first.publish("weather", Value(n=2))
    second = StateStore(db, clock)
    second.register("system", volatile=True)
    second.register("weather")
    second.restore()
    system = second.get("system")
    assert system is not None
    assert system.status == TopicStatus.ERROR
    assert system.data is None
    assert system.error is not None and system.error.message == NOT_YET_READ
    weather = second.get("weather")
    assert weather is not None and weather.status == TopicStatus.STALE


def test_is_volatile(clock: FakeClock) -> None:
    store = StateStore(Database(None), clock)
    store.register("system", volatile=True)
    store.register("weather")
    store.register("mail", disabled_reason="wyłączone")
    assert store.is_volatile("system") is True
    assert store.is_volatile("weather") is False
    assert store.is_volatile("mail") is False
