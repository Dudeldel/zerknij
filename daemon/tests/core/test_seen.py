from pathlib import Path

import pytest

from deskstation.core import seen as seen_module
from deskstation.core.db import Database
from deskstation.core.seen import BULK_THRESHOLD, SeenStore, new_item_payloads


def test_first_diff_only_seeds() -> None:
    seen = SeenStore(Database(None))
    assert seen.diff("mail", ["a", "b"]) == []
    assert seen.diff("mail", ["a", "b", "c"]) == ["c"]
    assert seen.diff("mail", ["a", "b", "c"]) == []


def test_seeded_empty_topic_reports_new_items() -> None:
    seen = SeenStore(Database(None))
    assert seen.diff("chat", []) == []
    assert seen.diff("chat", ["x"]) == ["x"]


def test_duplicates_are_reported_once() -> None:
    seen = SeenStore(Database(None))
    seen.diff("mail", [])
    assert seen.diff("mail", ["n", "n"]) == ["n"]


def test_seen_ids_survive_new_store_instance() -> None:
    db = Database(None)
    SeenStore(db).diff("mail", ["a"])
    assert SeenStore(db).diff("mail", ["a", "b"]) == ["b"]


def test_prune_keeps_newest() -> None:
    db = Database(None)
    db.add_seen("t", ["a", "b", "c"])
    db.prune_seen("t", 2)
    assert db.seen_ids("t") == {"b", "c"}


def test_new_item_payloads_single_and_bulk() -> None:
    assert new_item_payloads("mail", [("1", "Faktura")]) == [
        {"topic": "mail", "id": "1", "title": "Faktura"}
    ]
    at_threshold = [(str(i), "t") for i in range(BULK_THRESHOLD)]
    assert len(new_item_payloads("mail", at_threshold)) == BULK_THRESHOLD
    above = [(str(i), "t") for i in range(BULK_THRESHOLD + 1)]
    assert new_item_payloads("mail", above) == [{"topic": "mail", "count": BULK_THRESHOLD + 1}]


def test_new_ids_keep_input_order() -> None:
    seen = SeenStore(Database(None))
    seen.diff("mail", [])
    assert seen.diff("mail", ["c", "a", "b", "a"]) == ["c", "a", "b"]


def test_add_seen_refreshes_existing_id() -> None:
    db = Database(None)
    db.add_seen("t", ["a", "b", "c"])
    db.add_seen("t", ["a"])
    db.prune_seen("t", 2)
    assert db.seen_ids("t") == {"a", "c"}


def test_long_lived_current_id_is_never_reported_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(seen_module, "KEEP_PER_TOPIC", 3)
    seen = SeenStore(Database(None))
    seen.diff("chat", ["old"])
    for i in range(10):
        assert seen.diff("chat", ["old", f"m{i}"]) == [f"m{i}"]


def test_current_set_larger_than_keep_is_stable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(seen_module, "KEEP_PER_TOPIC", 3)
    seen = SeenStore(Database(None))
    current = [f"u{i}" for i in range(8)]
    seen.diff("chat", current)
    assert seen.diff("chat", [*current, "x"]) == ["x"]
    assert seen.diff("chat", [*current, "x"]) == []
    assert seen.diff("chat", [*current, "x"]) == []


def test_seen_ids_survive_database_reopen(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    try:
        SeenStore(db).diff("mail", ["a"])
    finally:
        db.close()
    db2 = Database(tmp_path / "state.db")
    try:
        assert SeenStore(db2).diff("mail", ["a", "b"]) == ["b"]
    finally:
        db2.close()
