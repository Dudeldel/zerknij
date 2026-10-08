import sqlite3
from typing import Any

import structlog

from deskstation.core.db import Database
from deskstation.core.events import EventBus, EventSubscription
from deskstation.core.seen import BULK_THRESHOLD, SeenStore
from deskstation.sources.new_items import announce_new_items
from tests.helpers.clock import FakeClock

END = "test.end"


class BrokenSeen(SeenStore):
    """Magazyn, którego `diff` pada jak uszkodzona albo zablokowana baza."""

    def __init__(self) -> None:
        super().__init__(Database(None))

    def diff(self, topic: str, current_ids: list[str]) -> list[str]:
        raise sqlite3.OperationalError("database is locked")


def fixture() -> tuple[SeenStore, EventBus, EventSubscription]:
    events = EventBus(FakeClock())
    return SeenStore(Database(None)), events, events.subscribe()


async def delivered(events: EventBus, subscription: EventSubscription) -> list[dict[str, Any]]:
    """Dane zdarzeń `new_item` wyemitowane do tej pory (znacznik końca zamiast czekania)."""
    events.emit(END, {})
    received: list[dict[str, Any]] = []
    while (event := await subscription.next()).kind != END:
        assert event.kind == "new_item"
        received.append(event.data)
    return received


async def test_first_call_only_seeds_the_topic() -> None:
    seen, events, subscription = fixture()
    announce_new_items(seen, events, "mail", [("1", "Faktura"), ("2", "Umowa")])
    assert await delivered(events, subscription) == []


async def test_one_new_item_is_announced_with_its_title() -> None:
    seen, events, subscription = fixture()
    announce_new_items(seen, events, "mail", [("1", "Faktura")])
    announce_new_items(seen, events, "mail", [("1", "Faktura"), ("2", "Umowa")])
    assert await delivered(events, subscription) == [{"topic": "mail", "id": "2", "title": "Umowa"}]


async def test_several_new_items_keep_the_order_of_the_topic() -> None:
    seen, events, subscription = fixture()
    announce_new_items(seen, events, "mail", [])
    announce_new_items(seen, events, "mail", [("c", "Trzeci"), ("a", "Pierwszy"), ("b", "Drugi")])
    assert await delivered(events, subscription) == [
        {"topic": "mail", "id": "c", "title": "Trzeci"},
        {"topic": "mail", "id": "a", "title": "Pierwszy"},
        {"topic": "mail", "id": "b", "title": "Drugi"},
    ]


async def test_many_new_items_become_one_bulk_event() -> None:
    seen, events, subscription = fixture()
    announce_new_items(seen, events, "mail", [])
    count = BULK_THRESHOLD + 1
    announce_new_items(seen, events, "mail", [(str(i), f"Tytuł {i}") for i in range(count)])
    assert count == 6
    assert await delivered(events, subscription) == [{"topic": "mail", "count": 6}]


async def test_already_seen_items_are_not_announced_again() -> None:
    seen, events, subscription = fixture()
    announce_new_items(seen, events, "mail", [])
    announce_new_items(seen, events, "mail", [("1", "Faktura")])
    announce_new_items(seen, events, "mail", [("1", "Faktura")])
    assert await delivered(events, subscription) == [
        {"topic": "mail", "id": "1", "title": "Faktura"}
    ]


async def test_duplicate_ids_are_announced_once() -> None:
    seen, events, subscription = fixture()
    announce_new_items(seen, events, "mail", [])
    announce_new_items(seen, events, "mail", [("1", "Faktura"), ("1", "Faktura (kopia)")])
    assert await delivered(events, subscription) == [
        {"topic": "mail", "id": "1", "title": "Faktura"}
    ]


async def test_topics_are_independent() -> None:
    seen, events, subscription = fixture()
    announce_new_items(seen, events, "mail", [])
    announce_new_items(seen, events, "chat", [("1", "Cześć")])  # pierwsze wywołanie czatu
    announce_new_items(seen, events, "mail", [("1", "Faktura")])
    assert await delivered(events, subscription) == [
        {"topic": "mail", "id": "1", "title": "Faktura"}
    ]


async def test_store_failure_is_logged_without_ids_or_titles() -> None:
    events = EventBus(FakeClock())
    subscription = events.subscribe()
    with structlog.testing.capture_logs() as logs:
        announce_new_items(BrokenSeen(), events, "mail", [("SEKRET-ID", "SEKRETNY TYTUŁ")])
    assert logs == [
        {
            "event": "seen_store_failed",
            "topic": "mail",
            "error": "OperationalError",
            "log_level": "warning",
        }
    ]
    assert await delivered(events, subscription) == []
