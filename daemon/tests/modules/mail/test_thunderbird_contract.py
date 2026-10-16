"""Thunderbird extension–daemon contract: reference `mail_state` from JS tests, shared limits."""

import json
import re
from pathlib import Path

import pytest

from zerknij.modules.mail import hub
from zerknij.modules.mail.config import MailAccountConfig, MailConfig, WebmailUrlConfig
from zerknij.modules.mail.hub import MailState
from zerknij.modules.mail.source import build_mail_view

EXTENSIONS = Path(__file__).parents[3] / "extensions"
FIXTURE = EXTENSIONS / "tests" / "thunderbird" / "fixtures" / "mail_state.json"
MAIL_STATE_JS = EXTENSIONS / "thunderbird" / "lib" / "mail_state.js"

# JS constant (name) -> Python constant in `zerknij.modules.mail.hub`.
NUMERIC_CONSTANTS = {
    "MAX_ACCOUNTS": "MAX_STATE_ACCOUNTS",
    "MAX_MESSAGES": "MAX_STATE_MESSAGES",
    "MAX_TEXT_CHARS": "MAX_TEXT_CHARS",
    "MAX_MESSAGE_ID_CHARS": "MAX_MESSAGE_ID_CHARS",
    "MAX_EMAIL_CHARS": "MAX_EMAIL_CHARS",
    "MIN_DATE_YEAR": "MIN_DATE_YEAR",
    "MAX_DATE_YEAR": "MAX_DATE_YEAR",
}

NUMBER_RE = re.compile(r"^export const ([A-Z_]+) = (\d+);$", re.MULTILINE)
PATTERN_RE = re.compile(r"^export const ACCOUNT_ID_PATTERN = /(.+)/;$", re.MULTILINE)

EXPECTED_VIEW = {
    "unread_total": 3,
    "accounts": [
        {"id": "account1", "label": "Praca", "email": "praca@example.invalid", "unread": 2},
        {"id": "account2", "label": "Poczta", "email": "poczta@example.invalid", "unread": 1},
    ],
    "messages": [
        {
            "id": "account1/CAF+ab/cd=ef@mail.example.invalid",
            "account_id": "account1",
            "from": "Nadawca Testowy",
            "subject": "Temat testowy 1",
            "received_at": "2026-10-02T10:15:00+02:00",
            "url": "https://mail.google.com/mail/u/?authuser=praca@example.invalid"
            "#search/rfc822msgid%3ACAF%2Bab%2Fcd%3Def%40mail.example.invalid",
        },
        {
            "id": "account2/20261002.2@example.invalid",
            "account_id": "account2",
            "from": "Kowalski, Jan",
            "subject": "Temat testowy 2",
            "received_at": "2026-10-02T09:00:00+02:00",
            "url": "https://poczta.example.org/",
        },
        {
            "id": "account1/md5:Zm9v+YmFy/w==",
            "account_id": "account1",
            "from": "",
            "subject": "",
            "received_at": "2026-10-02T00:30:00+02:00",
            "url": "https://mail.google.com/mail/u/?authuser=praca@example.invalid",
        },
    ],
}


def load_fixture() -> dict[str, object]:
    data: dict[str, object] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return data


def js_numbers(source: str) -> dict[str, int]:
    return {name: int(value) for name, value in NUMBER_RE.findall(source)}


def js_account_pattern(source: str) -> str:
    match = PATTERN_RE.search(source)
    assert match is not None, "brak ACCOUNT_ID_PATTERN jako literału /…/ w mail_state.js"
    return match.group(1)


def mail_config() -> MailConfig:
    return MailConfig(
        accounts=[
            MailAccountConfig(email="praca@example.invalid", label="Praca", webmail="gmail"),
            MailAccountConfig(
                email="poczta@example.invalid",
                label="Poczta",
                webmail=WebmailUrlConfig(url="https://poczta.example.org/"),
            ),
        ]
    )


def test_fixture_passes_daemon_model() -> None:
    MailState.model_validate(load_fixture())


def test_fixture_builds_expected_topic() -> None:
    state = MailState.model_validate(load_fixture())
    view = build_mail_view(state, mail_config(), max_items=20)
    assert view.data.model_dump(mode="json") == EXPECTED_VIEW


def test_changed_fixture_field_breaks_the_contract() -> None:
    data = load_fixture()
    messages = data["messages"]
    assert isinstance(messages, list)
    messages[0]["subject"] = "Temat testowy 9"
    view = build_mail_view(MailState.model_validate(data), mail_config(), max_items=20)
    assert view.data.model_dump(mode="json") != EXPECTED_VIEW


def test_js_constants_match_python() -> None:
    source = MAIL_STATE_JS.read_text(encoding="utf-8")
    numbers = js_numbers(source)
    for js_name, py_name in NUMERIC_CONSTANTS.items():
        assert js_name in numbers, f"brak {js_name} w mail_state.js"
        assert numbers[js_name] == getattr(hub, py_name), js_name
    assert js_account_pattern(source) == hub.ACCOUNT_ID_PATTERN


@pytest.mark.parametrize("js_name", sorted(NUMERIC_CONSTANTS))
def test_changed_js_constant_is_detected(js_name: str) -> None:
    source = MAIL_STATE_JS.read_text(encoding="utf-8")
    changed = re.sub(
        rf"^export const {js_name} = (\d+);$",
        lambda m: f"export const {js_name} = {int(m.group(1)) + 1};",
        source,
        flags=re.MULTILINE,
    )
    assert js_numbers(changed)[js_name] != getattr(hub, NUMERIC_CONSTANTS[js_name])


def test_changed_js_pattern_is_detected() -> None:
    source = MAIL_STATE_JS.read_text(encoding="utf-8").replace("{1,64}", "{1,63}")
    assert js_account_pattern(source) != hub.ACCOUNT_ID_PATTERN
