"""Topic `mail` (M5, task 2): webmail links, `sender_name`, `build_mail_view`, filter, schema."""

from datetime import datetime

import pytest

from tests.helpers.clock import FakeClock
from tests.helpers.mail import (
    OTHER_EMAIL,
    OUTLOOK_EMAIL,
    POCZTA_EMAIL,
    POCZTA_URL,
    PRIVATE_EMAIL,
    WORK_EMAIL,
    mail_config,
    mail_state,
    tb_account,
    tb_message,
)
from zerknij.api.schema import build_schema
from zerknij.core.clock import TZ
from zerknij.core.db import Database
from zerknij.core.store import StateStore
from zerknij.core.topics import TopicState, TopicStatus
from zerknij.modules.mail.config import MailAccountConfig, MailConfig, WebmailUrlConfig
from zerknij.modules.mail.hub import MailState
from zerknij.modules.mail.source import (
    build_mail_view,
    gmail_inbox_url,
    gmail_message_url,
    message_url,
    new_mail_filter,
    sender_name,
)


def _state(**kwargs: object) -> MailState:
    return MailState.model_validate(mail_state(**kwargs))  # type: ignore[arg-type]


# --- Review Focus 4: links ----------------------------------------------------------------------


def test_gmail_inbox_url() -> None:
    assert gmail_inbox_url("jan.kowalski@example.com") == (
        "https://mail.google.com/mail/u/?authuser=jan.kowalski@example.com"
    )


def test_gmail_message_url_encodes_special_chars() -> None:
    assert gmail_message_url("jan.kowalski@example.com", "CAF+ab/cd=ef@mail.example.invalid") == (
        "https://mail.google.com/mail/u/?authuser=jan.kowalski@example.com"
        "#search/rfc822msgid%3ACAF%2Bab%2Fcd%3Def%40mail.example.invalid"
    )
    assert gmail_message_url("a+b@example.invalid", "x%y#z?w&v@example.invalid") == (
        "https://mail.google.com/mail/u/?authuser=a%2Bb@example.invalid"
        "#search/rfc822msgid%3Ax%25y%23z%3Fw%26v%40example.invalid"
    )


def test_message_url_gmail_and_webmail() -> None:
    gmail = MailAccountConfig(email=WORK_EMAIL, label="Praca", webmail="gmail")
    assert message_url(gmail, "md5:Zm9v+YmFy/w==") == gmail_inbox_url(WORK_EMAIL)
    assert message_url(gmail, "abc@example.invalid") == gmail_message_url(
        WORK_EMAIL, "abc@example.invalid"
    )
    poczta = MailAccountConfig(
        email=POCZTA_EMAIL, label="Poczta", webmail=WebmailUrlConfig(url=POCZTA_URL)
    )
    assert message_url(poczta, "abc@example.invalid") == POCZTA_URL
    assert message_url(poczta, "md5:xyz") == POCZTA_URL


# --- sender_name --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "author,expected",
    [
        ("Jan Kowalski <jan@example.invalid>", "Jan Kowalski"),
        ('"Kowalski, Jan" <jan@example.invalid>', "Kowalski, Jan"),
        ("Kowalski, Jan <jan@example.invalid>", "Kowalski, Jan"),
        ("<jan@example.invalid>", "jan@example.invalid"),
        ("jan@example.invalid", "jan@example.invalid"),
        ("", ""),
        ("Zażółć Gęślą <z@example.invalid>", "Zażółć Gęślą"),
        ("  Jan   Kowalski   <jan@example.invalid> ", "Jan Kowalski"),
    ],
)
def test_sender_name(author: str, expected: str) -> None:
    assert sender_name(author) == expected


def test_sender_name_truncated() -> None:
    result = sender_name("A" * 200 + " <a@example.invalid>")
    assert len(result) == 140
    assert result.endswith("…")


# --- build_mail_view ----------------------------------------------------------------------------


def test_build_mail_view_matches_config_accounts() -> None:
    state = _state(
        accounts=[
            tb_account("account1", WORK_EMAIL),
            tb_account("account2", "PRYWATNY@example.invalid"),
            tb_account("account3", POCZTA_EMAIL),
            tb_account("account4", OUTLOOK_EMAIL),
            tb_account("account5", OTHER_EMAIL),
        ],
        unread_counts={
            "account1": 120,
            "account2": 3,
            "account3": 0,
            "account4": 7,
            "account5": 9,
        },
        messages=[
            tb_message("account1", "m1@example.invalid", tb_id=1),
            tb_message("account2", "m2@example.invalid", tb_id=2),
            tb_message("account3", "m3@example.invalid", tb_id=3),
            tb_message("account5", "m5@example.invalid", tb_id=5),
        ],
    )
    view = build_mail_view(state, mail_config(), max_items=20)
    assert [a.label for a in view.data.accounts] == ["Praca", "Prywatny", "Poczta", "Outlook"]
    assert [a.email for a in view.data.accounts] == [
        WORK_EMAIL,
        PRIVATE_EMAIL,
        POCZTA_EMAIL,
        OUTLOOK_EMAIL,
    ]
    assert [a.id for a in view.data.accounts] == ["account1", "account2", "account3", "account4"]
    assert view.data.unread_total == 130
    assert [m.account_id for m in view.data.messages] == ["account1", "account2", "account3"]
    assert view.data.messages[0].received_at.isoformat() == "2026-10-02T10:15:00+02:00"
    assert view.data.messages[0].url == gmail_message_url(WORK_EMAIL, "m1@example.invalid")


def test_build_mail_view_variants() -> None:
    config = MailConfig(
        accounts=[MailAccountConfig(email=WORK_EMAIL, label="Praca", webmail="gmail")]
    )
    # A config account missing from the state → absent from accounts.
    empty = _state(accounts=[tb_account("account1", OTHER_EMAIL)], unread_counts={"account1": 0})
    assert build_mail_view(empty, config, max_items=20).data.accounts == []

    # A second Thunderbird account with the work address → its messages skipped.
    state = _state(
        accounts=[tb_account("account1", WORK_EMAIL), tb_account("account9", WORK_EMAIL)],
        unread_counts={"account1": 1, "account9": 1},
        messages=[
            tb_message("account1", "keep@example.invalid", tb_id=1),
            tb_message("account9", "drop@example.invalid", tb_id=2),
        ],
    )
    view = build_mail_view(state, config, max_items=20)
    assert [a.id for a in view.data.accounts] == ["account1"]
    assert [m.id for m in view.data.messages] == ["account1/keep@example.invalid"]


def test_build_mail_view_dedup_and_tie_order() -> None:
    config = MailConfig(
        accounts=[MailAccountConfig(email=WORK_EMAIL, label="Praca", webmail="gmail")]
    )
    # The same message twice → one entry; two with the same date → ordered by id.
    state = _state(
        accounts=[tb_account("account1", WORK_EMAIL)],
        unread_counts={"account1": 2},
        messages=[
            tb_message("account1", "b@example.invalid", tb_id=1),
            tb_message("account1", "b@example.invalid", tb_id=1),
            tb_message("account1", "a@example.invalid", tb_id=2),
        ],
    )
    view = build_mail_view(state, config, max_items=20)
    assert [m.id for m in view.data.messages] == [
        "account1/a@example.invalid",
        "account1/b@example.invalid",
    ]


def test_build_mail_view_trims_to_max_items() -> None:
    config = MailConfig(
        accounts=[MailAccountConfig(email=WORK_EMAIL, label="Praca", webmail="gmail")]
    )
    messages = [
        tb_message(
            "account1",
            f"m{i:03d}@example.invalid",
            tb_id=i,
            date=f"2026-10-02T08:{i % 60:02d}:00.000Z",
        )
        for i in range(1, 26)
    ]
    state = _state(
        accounts=[tb_account("account1", WORK_EMAIL)],
        unread_counts={"account1": 25},
        messages=messages,
    )
    view = build_mail_view(state, config, max_items=20)
    assert len(view.data.messages) == 20
    assert len(view.messages) == 25


def test_build_mail_view_extreme_dates_do_not_raise() -> None:
    config = MailConfig(
        accounts=[MailAccountConfig(email=WORK_EMAIL, label="Praca", webmail="gmail")]
    )
    state = _state(
        accounts=[tb_account("account1", WORK_EMAIL)],
        unread_counts={"account1": 2},
        messages=[
            tb_message("account1", "old@example.invalid", tb_id=1, date="0001-01-01T00:00:00.000Z"),
            tb_message("account1", "new@example.invalid", tb_id=2, date="9998-12-31T23:59:59.999Z"),
        ],
    )
    view = build_mail_view(state, config, max_items=20)
    assert len(view.data.messages) == 2


def test_topic_size_fits_16kb() -> None:
    accounts = [
        tb_account("account1", WORK_EMAIL),
        tb_account("account2", PRIVATE_EMAIL),
        tb_account("account3", POCZTA_EMAIL),
        tb_account("account4", OUTLOOK_EMAIL),
    ]
    counts = {"account1": 5, "account2": 5, "account3": 5, "account4": 5}
    account_ids = ["account1", "account2", "account3", "account4"]
    messages = []
    for i in range(20):
        account_id = account_ids[i % 4]
        messages.append(
            tb_message(
                account_id,
                ("id" + f"{i:03d}" + "a" * 55)[:60] + "@x",
                tb_id=i + 1,
                date=f"2026-10-02T08:{i % 60:02d}:00.000Z",
                sender="b" * 140,
                subject="a" * 140,
            )
        )
    state = _state(accounts=accounts, unread_counts=counts, messages=messages)
    view = build_mail_view(state, mail_config(), max_items=20)
    topic = TopicState(
        status=TopicStatus.OK,
        updated_at=datetime(2026, 10, 2, 10, 15, tzinfo=TZ),
        data=view.data.model_dump(mode="json"),
    )
    assert len(topic.model_dump_json().encode("utf-8")) <= 16384


# --- new_mail_filter ----------------------------------------------------------------------------


def test_new_mail_filter_without_full_previous() -> None:
    config = MailConfig(
        accounts=[MailAccountConfig(email=WORK_EMAIL, label="Praca", webmail="gmail")]
    )
    short = _state(
        accounts=[tb_account("account1", WORK_EMAIL)],
        unread_counts={"account1": 1},
        messages=[tb_message("account1", "m@example.invalid")],
    )
    predicate = new_mail_filter(None, build_mail_view(short, config, max_items=50).messages)
    assert predicate("anything") is True
    predicate = new_mail_filter(short, [])  # fewer than 50 in the previous one
    assert predicate("anything") is True


def test_new_mail_filter_with_full_previous() -> None:
    config = MailConfig(
        accounts=[MailAccountConfig(email=WORK_EMAIL, label="Praca", webmail="gmail")]
    )
    tb = [
        tb_message(
            "account1",
            f"m{i:03d}@example.invalid",
            tb_id=i + 1,
            date=f"2026-10-02T09:{i:02d}:00.000Z",
        )
        for i in range(50)
    ]
    previous = _state(
        accounts=[tb_account("account1", WORK_EMAIL)],
        unread_counts={"account1": 50},
        messages=tb,
    )
    current = build_mail_view(previous, config, max_items=50).messages
    predicate = new_mail_filter(previous, current)
    # The oldest date is m000 (09:00); equal or earlier → False, later → True.
    assert predicate("account1/m000@example.invalid") is False
    assert predicate("account1/m049@example.invalid") is True


# --- schema -------------------------------------------------------------------------------------


def test_schema_has_mail_with_from_field() -> None:
    schema = build_schema()
    mail = schema["topics"]["mail"]
    message_def = next(
        sub for name, sub in mail["$defs"].items() if "received_at" in sub.get("properties", {})
    )
    assert "from" in message_def["properties"]
    assert "sender" not in message_def["properties"]


def test_published_data_uses_from_key() -> None:
    config = MailConfig(
        accounts=[MailAccountConfig(email=WORK_EMAIL, label="Praca", webmail="gmail")]
    )
    state = _state(
        accounts=[tb_account("account1", WORK_EMAIL)],
        unread_counts={"account1": 1},
        messages=[tb_message("account1", "m@example.invalid")],
    )
    view = build_mail_view(state, config, max_items=20)
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    store.register("mail")
    store.publish("mail", view.data)
    data = store.get("mail")
    assert data is not None and data.data is not None
    assert "from" in data.data["messages"][0]
    assert "sender" not in data.data["messages"][0]
