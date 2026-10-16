"""Action `mail.open` (M5, task 3): URL and `match` come only from the `mail` topic."""

from typing import Any

import pytest

from tests.helpers.clock import FakeClock
from tests.helpers.mail import (
    OUTLOOK_URL,
    POCZTA_URL,
    WORK_EMAIL,
    mail_config,
    mail_state,
    tb_message,
)
from tests.helpers.opener import RecordingOpener
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.db import Database
from zerknij.core.store import StateStore
from zerknij.core.topics import ErrorKind
from zerknij.modules.mail.actions import (
    NO_ACCOUNT,
    NOT_FOUND,
    MailOpenParams,
    register_mail_actions,
)
from zerknij.modules.mail.config import MailAccountConfig, MailConfig
from zerknij.modules.mail.hub import MailState
from zerknij.modules.mail.source import (
    MAIL_ID_MAX_CHARS,
    build_mail_view,
    gmail_inbox_url,
    gmail_message_url,
)
from zerknij.platform.launcher import LaunchError

GMAIL_ID = "account1/work-msg@example.invalid"
POCZTA_ID = "account3/poczta-msg@example.invalid"
OUTLOOK_ID = "account4/outlook-msg@example.invalid"
MD5_ID = "account1/md5:Zm9v+YmFy/w=="


def default_state() -> dict[str, Any]:
    return mail_state(
        unread_counts={"account1": 2, "account2": 0, "account3": 1, "account4": 1},
        messages=[
            tb_message("account1", "work-msg@example.invalid", tb_id=1),
            tb_message("account3", "poczta-msg@example.invalid", tb_id=2),
            tb_message("account4", "outlook-msg@example.invalid", tb_id=3),
            tb_message("account1", "md5:Zm9v+YmFy/w==", tb_id=4),
        ],
    )


def make_env(
    *, config: MailConfig | None = None, publish: bool = True, state: dict[str, Any] | None = None
) -> tuple[ActionRegistry, StateStore, RecordingOpener]:
    store = StateStore(Database(None), FakeClock())
    store.register("mail")
    build_config = mail_config()  # the topic is always built with the full config
    if publish:
        view = build_mail_view(
            MailState.model_validate(state or default_state()), build_config, max_items=20
        )
        store.publish("mail", view.data)
    registry = ActionRegistry()
    opener = RecordingOpener()
    register_mail_actions(registry, store=store, opener=opener, config=config or build_config)
    return registry, store, opener


async def error_of(
    registry: ActionRegistry, params: dict[str, Any], *, active: bool = True
) -> ActionError:
    with pytest.raises(ActionError) as info:
        await registry.invoke("mail.open", params, active=active)
    return info.value


async def test_registers_mail_open() -> None:
    registry, *_ = make_env()
    assert "mail.open" in registry.names()


async def test_gmail_message_opens_with_match() -> None:
    registry, _, opener = make_env()
    link = gmail_message_url(WORK_EMAIL, "work-msg@example.invalid")
    assert await registry.invoke("mail.open", {"id": GMAIL_ID}, active=True) == {}
    assert opener.urls == [link]
    assert opener.matches == [link]


async def test_o2_and_outlook_open_without_match() -> None:
    registry, _, opener = make_env()
    assert await registry.invoke("mail.open", {"id": POCZTA_ID}, active=True) == {}
    assert await registry.invoke("mail.open", {"id": OUTLOOK_ID}, active=True) == {}
    assert opener.urls == [POCZTA_URL, OUTLOOK_URL]
    assert opener.matches == [None, None]


async def test_md5_gmail_opens_inbox_with_match() -> None:
    registry, _, opener = make_env()
    inbox = gmail_inbox_url(WORK_EMAIL)
    assert await registry.invoke("mail.open", {"id": MD5_ID}, active=True) == {}
    assert opener.urls == [inbox]
    assert opener.matches == [inbox]


async def test_unknown_id_is_not_found() -> None:
    registry, _, opener = make_env()
    error = await error_of(registry, {"id": "account1/nope@example.invalid"})
    assert error.code == "not_found"
    assert error.message == NOT_FOUND
    assert opener.urls == []


async def test_error_topic_without_data_is_not_found() -> None:
    registry, _, opener = make_env(publish=False)
    assert (await error_of(registry, {"id": GMAIL_ID})).code == "not_found"
    assert opener.urls == []


async def test_stale_topic_with_data_still_works() -> None:
    registry, store, _opener = make_env()
    store.fail("mail", ErrorKind.UNAVAILABLE, "Thunderbird niepołączony")
    state = store.get("mail")
    assert state is not None and state.status == "stale"
    assert await registry.invoke("mail.open", {"id": GMAIL_ID}, active=True) == {}


async def test_account_not_in_config_is_no_account() -> None:
    # Topic built from the Poczta account, but the action config has only Gmail accounts
    # (topic from a previous config).
    gmail_only = MailConfig(
        accounts=[MailAccountConfig(email=WORK_EMAIL, label="Praca", webmail="gmail")]
    )
    registry, _, opener = make_env(config=gmail_only)
    error = await error_of(registry, {"id": POCZTA_ID})
    assert error.code == "not_found"
    assert error.message == NO_ACCOUNT
    assert opener.urls == []


async def test_launch_error_is_failed() -> None:
    registry, _, opener = make_env()
    opener.error = LaunchError("Nie udało się wywołać systemd-run dla google-chrome")
    error = await error_of(registry, {"id": GMAIL_ID})
    assert error.code == "failed"
    assert error.message == "mail.open: Nie udało się wywołać systemd-run dla google-chrome"


async def test_locked_is_refused_without_open() -> None:
    registry, _, opener = make_env()
    assert (await error_of(registry, {"id": GMAIL_ID}, active=False)).code == "locked"
    assert opener.urls == []


@pytest.mark.parametrize(
    "params",
    [
        {"id": ""},
        {"id": "x" * (MAIL_ID_MAX_CHARS + 1)},
        {"id": 5},
        {"id": "x", "url": "https://e/"},
    ],
)
async def test_invalid_params(params: dict[str, Any]) -> None:
    registry, _, opener = make_env()
    assert (await error_of(registry, params)).code == "invalid_params"
    assert opener.urls == []


def test_params_model_limit() -> None:
    assert MailOpenParams(id="x" * MAIL_ID_MAX_CHARS).id == "x" * MAIL_ID_MAX_CHARS
