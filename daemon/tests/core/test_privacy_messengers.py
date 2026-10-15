"""Counter of the `messengers` topic in the gate (spec §6) and `new_item` after the lock (M4)."""

from typing import Any

from tests.helpers.clock import FakeClock
from zerknij.catalog import full_catalog
from zerknij.core.events import Event
from zerknij.core.privacy import PrivacyGate
from zerknij.core.topics import TopicState, TopicStatus

NOW = FakeClock().now()


def ok(data: dict[str, Any]) -> TopicState:
    return TopicState(status=TopicStatus.OK, updated_at=NOW, data=data)


DATA = {"messenger": {"unread": 3, "open": True}, "whatsapp": {"unread": 2, "open": True}}


def test_locked_shows_sum_of_unread() -> None:
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_topic(
        "messengers", ok(DATA), active=False
    )
    assert projected.status == TopicStatus.REDACTED
    assert projected.data == {"count": 5}


def test_locked_without_counts_hides_data() -> None:
    projected = PrivacyGate(show_counts=False, policy=full_catalog().privacy()).project_topic(
        "messengers", ok(DATA), active=False
    )
    assert projected.data is None


def test_counter_is_fail_closed() -> None:
    bad = {"messenger": {"unread": "3", "open": True}, "whatsapp": {"unread": 2, "open": True}}
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_topic(
        "messengers", ok(bad), active=False
    )
    assert projected.data is None


def test_new_item_when_locked_keeps_topic_and_count() -> None:
    event = Event(
        kind="new_item",
        at=NOW,
        data={"topic": "messengers", "id": "messenger", "title": "Messenger"},
    )
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_event(
        event, active=False
    )
    assert projected.data == {"topic": "messengers", "count": 1}


def test_counter_rejects_bool_and_negative_parts() -> None:
    gate = PrivacyGate(show_counts=True, policy=full_catalog().privacy())
    for messenger, whatsapp in ((True, 2), (3, -1), (-3, 5)):
        data = {
            "messenger": {"unread": messenger, "open": True},
            "whatsapp": {"unread": whatsapp, "open": True},
        }
        assert gate.project_topic("messengers", ok(data), active=False).data is None
