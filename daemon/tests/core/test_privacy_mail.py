"""Bramka prywatności dla `mail` (M5, zadanie 2, Review Focus 2)."""

from typing import Any

from deskstation.core.events import Event
from deskstation.core.privacy import PrivacyGate
from deskstation.core.topics import TopicState, TopicStatus
from tests.helpers.clock import FakeClock

SECRET = "SEKRET"


def mail_data(unread_total: Any) -> dict[str, Any]:
    return {
        "unread_total": unread_total,
        "accounts": [
            {"id": "account1", "label": "SEKRET", "email": "SEKRET@example.invalid", "unread": 37}
        ],
        "messages": [
            {
                "id": "account1/SEKRET@example.invalid",
                "account_id": "account1",
                "from": "SEKRET",
                "subject": "SEKRET",
                "received_at": "2026-10-02T10:15:00+02:00",
                "url": "https://mail.google.com/SEKRET",
            },
            {
                "id": "account1/SEKRET2@example.invalid",
                "account_id": "account1",
                "from": "SEKRET",
                "subject": "SEKRET",
                "received_at": "2026-10-02T10:14:00+02:00",
                "url": "https://mail.google.com/SEKRET2",
            },
        ],
    }


def test_mail_redacted_to_count_when_locked() -> None:
    gate = PrivacyGate(show_counts=True)
    state = TopicState(status=TopicStatus.OK, updated_at=FakeClock().now(), data=mail_data(37))
    projected = gate.project_topic("mail", state, active=False)
    assert projected.status == TopicStatus.REDACTED
    assert projected.data == {"count": 37}
    assert SECRET not in projected.model_dump_json()


def test_mail_hidden_without_counts() -> None:
    gate = PrivacyGate(show_counts=False)
    state = TopicState(status=TopicStatus.OK, data=mail_data(37))
    assert gate.project_topic("mail", state, active=False).data is None


def test_mail_invalid_count_is_hidden() -> None:
    gate = PrivacyGate(show_counts=True)
    state = TopicState(status=TopicStatus.OK, data=mail_data("7"))
    assert gate.project_topic("mail", state, active=False).data is None


def test_new_item_event_keeps_only_topic_and_count() -> None:
    gate = PrivacyGate(show_counts=True)
    event = Event(
        kind="new_item",
        at=FakeClock().now(),
        data={"topic": "mail", "id": "account1/SEKRET@example.invalid", "title": "SEKRET"},
    )
    projected = gate.project_event(event, active=False)
    assert projected.data == {"topic": "mail", "count": 1}
    assert SECRET not in projected.model_dump_json()
