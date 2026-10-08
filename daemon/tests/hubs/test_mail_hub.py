"""MailHub (M5, zadanie 1): walidacja `mail_state`, brak treści poczty w logach (przegląd głęboki)."""

import asyncio
import io
import json
import logging
import sqlite3
from datetime import UTC, datetime
from typing import Any

import pytest
import structlog
from aiohttp.test_utils import TestClient

from deskstation.hubs.mail import MailHub
from deskstation.logging_setup import HANDLER_NAME, configure_logging
from tests.helpers.clock import FakeClock
from tests.helpers.extension import connect_extension
from tests.helpers.mail import (
    TOKEN,
    AiohttpClient,
    mail_state,
    serve_hub,
    tb_account,
    tb_message,
)
from tests.helpers.wait import wait_until

SECRET = "SEKRET"


@pytest.fixture
def journal() -> Any:
    root = logging.getLogger()
    root_level = root.level
    quiet = {name: logging.getLogger(name).level for name in ("httpx", "httpcore", "aiohttp")}
    configure_logging("DEBUG")
    structlog.configure(cache_logger_on_first_use=False)
    buffer = io.StringIO()
    [handler] = [h for h in root.handlers if h.get_name() == HANDLER_NAME]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(buffer)
    yield buffer
    structlog.reset_defaults()
    for old in [h for h in root.handlers if h.get_name() == HANDLER_NAME]:
        root.removeHandler(old)
    root.setLevel(root_level)
    for name, level in quiet.items():
        logging.getLogger(name).setLevel(level)


def entries(journal: io.StringIO, event: str | None = None) -> list[dict[str, Any]]:
    lines = [json.loads(line) for line in journal.getvalue().splitlines()]
    return [line for line in lines if event is None or line["event"] == event]


def good_state() -> dict[str, Any]:
    return mail_state(
        messages=[tb_message("account1", "1.test@example.invalid")],
        unread_counts={"account1": 1, "account2": 0, "account3": 0, "account4": 0},
    )


# --- poprawny stan -------------------------------------------------------------------------------


def test_valid_state_is_kept(clock: FakeClock) -> None:
    hub = MailHub(clock)
    hub.on_message("mail_state", good_state())
    state = hub.mail_state
    assert state is not None
    assert state.messages[0].sender == "Nadawca Testowy <nadawca@example.invalid>"
    assert state.messages[0].date == datetime(2026, 10, 2, 8, 15, tzinfo=UTC)


async def test_valid_state_wakes_subscription_once(clock: FakeClock) -> None:
    hub = MailHub(clock)
    sub = hub.subscribe()
    await sub.wait()  # pierwsze budzenie (początkowe) skonsumowane
    hub.on_message("mail_state", good_state())
    await asyncio.wait_for(sub.wait(), 1.0)  # budzenie po poprawnym stanie
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(sub.wait(), 0.05)
    sub.close()


def test_extra_fields_accepted(clock: FakeClock) -> None:
    hub = MailHub(clock)
    accounts = [{**tb_account("account1", "a@example.invalid"), "x": "SEKRET"}]
    state = {
        "x": "SEKRET",
        "accounts": accounts,
        "unread_counts": {"account1": 0},
        "messages": [{**tb_message("account1", "m@example.invalid"), "x": "SEKRET"}],
    }
    hub.on_message("mail_state", state)
    assert hub.mail_state is not None


# --- Review Focus 1 i 5: treść poczty nie trafia do logów ---------------------------------------


def _secret_message(**over: Any) -> dict[str, Any]:
    base = {
        "tb_id": 1,
        "message_id": "SEKRET.id@example.invalid",
        "account_id": "account1",
        "from": "SEKRET Nadawca <sekret@example.invalid>",
        "subject": "SEKRET temat",
        "date": "2026-10-02T08:15:00.000Z",
    }
    base.update(over)
    return base


def _secret_accounts() -> list[dict[str, Any]]:
    return [{"id": "account1", "name": "SEKRET", "email": "SEKRET1@example.invalid"}]


def _state(accounts: Any, unread_counts: Any, messages: Any) -> dict[str, Any]:
    return {"accounts": accounts, "unread_counts": unread_counts, "messages": messages}


def bad_states() -> list[tuple[str, dict[str, Any]]]:
    acc = _secret_accounts()
    single = {"account1": 1}
    return [
        ("unread_minus", _state(acc, {"account1": -1}, [_secret_message()])),
        ("unread_bool", _state(acc, {"account1": True}, [_secret_message()])),
        ("unread_str", _state(acc, {"account1": "3"}, [_secret_message()])),
        (
            "too_many_messages",
            _state(
                acc,
                single,
                [
                    _secret_message(message_id=f"SEKRET{i}@example.invalid", tb_id=i + 1)
                    for i in range(51)
                ],
            ),
        ),
        (
            "message_id_long",
            _state(acc, single, [_secret_message(message_id="SEKRET" + "a" * 993)]),
        ),
        ("message_id_empty", _state(acc, single, [_secret_message(message_id="")])),
        ("subject_long", _state(acc, single, [_secret_message(subject="SEKRET" + "a" * 295)])),
        ("date_no_tz", _state(acc, single, [_secret_message(date="2026-10-02T08:15:00")])),
        ("date_number", _state(acc, single, [_secret_message(date=1696230000)])),
        (
            "date_out_of_range",
            _state(acc, single, [_secret_message(date="9999-12-31T23:30:00.000Z")]),
        ),
        ("tb_id_zero", _state(acc, single, [_secret_message(tb_id=0)])),
        ("tb_id_bool", _state(acc, single, [_secret_message(tb_id=True)])),
        (
            "account_id_slash",
            _state(
                [{"id": "a/b", "name": "SEKRET", "email": "SEKRET@example.invalid"}],
                {"a/b": 0},
                [_secret_message(account_id="a/b")],
            ),
        ),
        (
            "duplicate_account_id",
            _state(
                [
                    {"id": "account1", "name": "SEKRET", "email": "SEKRET1@example.invalid"},
                    {"id": "account1", "name": "SEKRET", "email": "SEKRET2@example.invalid"},
                ],
                single,
                [_secret_message()],
            ),
        ),
        ("account_without_count", _state(acc, {}, [_secret_message()])),
        (
            "message_account_outside",
            _state(acc, single, [_secret_message(account_id="account9")]),
        ),
        (
            "message_without_from",
            _state(acc, single, [{k: v for k, v in _secret_message().items() if k != "from"}]),
        ),
        ("accounts_as_string", _state("SEKRET", single, [])),
    ]


@pytest.mark.parametrize("name,payload", bad_states(), ids=[case[0] for case in bad_states()])
def test_bad_state_rejected_without_leak(
    clock: FakeClock, journal: io.StringIO, name: str, payload: dict[str, Any]
) -> None:
    hub = MailHub(clock)
    hub.on_message("mail_state", good_state())
    kept = hub.mail_state
    assert kept is not None

    hub.on_message("mail_state", payload)

    assert hub.mail_state is kept  # wcześniejszy poprawny stan zostaje
    bad = entries(journal, "ext_bad_frame")
    assert len(bad) == 1
    assert bad[0]["reason"] == "fields"
    assert bad[0]["type"] == "mail_state"
    assert bad[0]["ext"] == "thunderbird"
    assert SECRET not in journal.getvalue()


# --- samotne surogaty (pełna ścieżka ramki) -----------------------------------------------------


async def _connect(client: TestClient[Any, Any]) -> Any:
    base = f"http://{client.host}:{client.port}"
    return await connect_extension(client.session, base, "thunderbird", token=TOKEN)


async def test_lone_surrogate_becomes_replacement(
    aiohttp_client: AiohttpClient, clock: FakeClock
) -> None:
    hub = MailHub(clock)
    client = await serve_hub(aiohttp_client, hub)
    ws, config = await _connect(client)
    assert config == {"v": 1, "type": "config"}

    state = mail_state(
        messages=[tb_message("account1", "m@example.invalid", subject="a\ud83db")],
        unread_counts={"account1": 1, "account2": 0, "account3": 0, "account4": 0},
    )
    await ws.send_json({"v": 1, "type": "mail_state", **state})
    await wait_until(lambda: hub.mail_state is not None)
    kept = hub.mail_state
    assert kept is not None
    assert kept.messages[0].subject == "a�b"

    emoji = mail_state(
        messages=[tb_message("account1", "m2@example.invalid", subject="😀")],
        unread_counts={"account1": 1, "account2": 0, "account3": 0, "account4": 0},
    )
    await ws.send_json({"v": 1, "type": "mail_state", **emoji})
    await wait_until(
        lambda: hub.mail_state is not None and hub.mail_state.messages[0].subject == "😀"
    )

    # Stan przechodzi serializację JSON i zapis do SQLite bez wyjątku.
    dumped = hub.mail_state.model_dump(mode="json") if hub.mail_state else {}
    text = json.dumps(dumped, ensure_ascii=False)
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (data TEXT)")
    conn.execute("INSERT INTO t VALUES (?)", (text,))
    conn.close()
    await ws.close()


# --- połączenie i rozłączenie -------------------------------------------------------------------


def test_connected_and_disconnected_clear_state(clock: FakeClock) -> None:
    hub = MailHub(clock)
    hub.on_message("mail_state", good_state())
    hub.on_connected()
    assert hub.mail_state is None
    hub.on_message("mail_state", good_state())
    hub.on_disconnected()
    assert hub.mail_state is None


def test_other_message_type_ignored(clock: FakeClock, journal: io.StringIO) -> None:
    hub = MailHub(clock)
    hub.on_message("mail_state", good_state())
    kept = hub.mail_state
    hub.on_message("tabs", {"tabs": []})
    assert hub.mail_state is kept
    assert len(entries(journal, "ext_message_ignored")) == 1


async def test_over_websocket(aiohttp_client: AiohttpClient, clock: FakeClock) -> None:
    hub = MailHub(clock)
    client = await serve_hub(aiohttp_client, hub)
    ws, config = await _connect(client)
    assert config == {"v": 1, "type": "config"}

    await ws.send_json({"v": 1, "type": "mail_state", **mail_state()})
    await wait_until(lambda: hub.mail_state is not None)

    await ws.close()
    await wait_until(lambda: hub.mail_state is None and hub.health().connected is False)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()
