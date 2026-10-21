"""The whole daemon with the Thunderbird extension while locked (M5, task 3, Review Focus 2)."""

import json
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from tests.helpers.extension import connect_extension
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.mail import (
    OTHER_EMAIL,
    OUTLOOK_EMAIL,
    POCZTA_EMAIL,
    PRIVATE_EMAIL,
    TOKEN,
    WORK_EMAIL,
    mail_config,
    mail_state,
    tb_account,
    tb_message,
)
from tests.helpers.opener import RecordingOpener
from tests.helpers.wait import wait_until
from tests.modules.atlassian.test_app import post_action, receive_text_until
from tests.test_app import AUTH, make_daemon, status
from zerknij.core.topics import TopicStatus
from zerknij.modules import browser as browser_module
from zerknij.modules.mail.hub import MailHub
from zerknij.modules.mail.source import gmail_message_url

pytestmark = pytest.mark.linux_only

SECRET = "SEKRET"


def _accounts() -> list[dict[str, Any]]:
    return [
        tb_account("account1", WORK_EMAIL),
        tb_account("account2", PRIVATE_EMAIL),
        tb_account("account3", POCZTA_EMAIL),
        tb_account("account4", OUTLOOK_EMAIL),
        tb_account("account5", OTHER_EMAIL),
    ]


def _message(account_id: str, message_id: str, tb_id: int) -> dict[str, Any]:
    return tb_message(
        account_id,
        message_id,
        tb_id=tb_id,
        sender="SEKRET <s@example.invalid>",
        subject="SEKRET temat",
    )


def first_state() -> dict[str, Any]:
    return mail_state(
        accounts=_accounts(),
        unread_counts={"account1": 3, "account2": 1, "account3": 1, "account4": 1, "account5": 5},
        messages=[
            _message("account1", "a1-1@example.invalid", 1),
            _message("account1", "a1-2@example.invalid", 2),
            _message("account3", "a3-1@example.invalid", 3),
            _message("account5", "a5-1@example.invalid", 5),
        ],
    )


def second_state() -> dict[str, Any]:
    return mail_state(
        accounts=_accounts(),
        unread_counts={"account1": 4, "account2": 1, "account3": 1, "account4": 1, "account5": 5},
        messages=[
            _message("account1", "a1-new@example.invalid", 9),
            _message("account1", "a1-1@example.invalid", 1),
            _message("account1", "a1-2@example.invalid", 2),
            _message("account3", "a3-1@example.invalid", 3),
            _message("account5", "a5-1@example.invalid", 5),
        ],
    )


async def send_state(ws: aiohttp.ClientWebSocketResponse, state: dict[str, Any]) -> None:
    await ws.send_json({"v": 1, "type": "mail_state", **state})


async def test_mail_redacted_and_actions_when_locked(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opener = RecordingOpener()
    monkeypatch.setattr(browser_module, "ChromeOpener", lambda *_a, **_k: opener)
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    daemon = make_daemon(private_bus, tmp_path / "state.db", mail=mail_config())
    await daemon.start()
    stopped = False
    try:
        port = daemon.server.bound_port
        base = f"http://127.0.0.1:{port}"
        async with (
            aiohttp.ClientSession(headers=AUTH) as http,
            http.ws_connect(f"{base}/api/v1/ws") as ws,
        ):
            ext_ws, config = await connect_extension(http, base, "thunderbird", token=TOKEN)
            assert config == {"v": 1, "type": "config"}

            await send_state(ext_ws, first_state())
            await wait_until(
                lambda: (
                    (s := daemon.store.get("mail")) is not None
                    and s.data is not None
                    and s.data["unread_total"] == 6
                    and len(s.data["messages"]) == 3
                )
            )

            def health_connected() -> bool:
                health = daemon.store.get("health")
                if health is None or health.data is None:
                    return False
                extensions = health.data["extensions"]
                return "thunderbird" in extensions and extensions["thunderbird"]["connected"]

            await wait_until(health_connected)

            desktop.session.set_locked(True)
            locked_text = await receive_text_until(ws, "locked")
            locked = json.loads(locked_text)["topics"]
            assert locked["mail"]["status"] == "redacted"
            assert locked["mail"]["data"] == {"count": 6}
            assert locked["health"]["data"]["extensions"]["thunderbird"]["connected"] is True
            assert SECRET not in locked_text

            # While locked: new mail account1, counter 4 → topic {count:7} and new_item {count:1}.
            await send_state(ext_ws, second_state())
            seen_topic = False
            seen_event = False
            texts: list[str] = []
            while not (seen_topic and seen_event):
                text = await ws.receive_str(timeout=3)
                texts.append(text)
                message = json.loads(text)
                if (
                    message["type"] == "topic"
                    and message["name"] == "mail"
                    and message["state"].get("data") == {"count": 7}
                ):
                    seen_topic = True
                if message["type"] == "event" and message["kind"] == "new_item":
                    assert message["data"] == {"topic": "mail", "count": 1}
                    seen_event = True
            assert SECRET not in "".join(texts)

            # mail.open while locked → 423 locked, nothing opened.
            new_id = "account1/a1-new@example.invalid"
            code, body = await post_action(http, port, "mail.open", {"id": new_id})
            assert code == 423
            assert body["error"]["code"] == "locked"
            assert opener.urls == []

            # After unlock the same action → 200 {} with the Gmail link of that message.
            desktop.session.set_locked(False)
            await receive_text_until(ws, "active")
            await wait_until(lambda: status(daemon, "mail") == TopicStatus.OK)
            code, body = await post_action(http, port, "mail.open", {"id": new_id})
            assert code == 200, body
            link = gmail_message_url(WORK_EMAIL, "a1-new@example.invalid")
            assert opener.urls == [link]
            assert opener.matches == [link]

            # Closing the extension socket → topic stale, extension not connected.
            await ext_ws.close()
            await wait_until(
                lambda: (
                    status(daemon, "mail") == TopicStatus.STALE
                    and (s := daemon.store.get("mail")) is not None
                    and s.error is not None
                    and s.error.message == "Thunderbird niepołączony"
                )
            )
            assert daemon.extensions["thunderbird"].health().connected is False
        await daemon.stop()
        stopped = True
    finally:
        if not stopped:
            await daemon.stop()
        desktop.bus.disconnect()


async def test_daemon_without_mail_section(private_bus: str, tmp_path: Path) -> None:
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    state = daemon.store.get("mail")
    assert state is not None and state.status == TopicStatus.DISABLED
    assert state.error is not None and state.error.message == "Brak sekcji mail w config.yaml"
    assert "mail.open" not in daemon.registry.names()
    assert "thunderbird" not in daemon.extensions

    await daemon.start()
    try:
        base = f"http://127.0.0.1:{daemon.server.bound_port}"
        async with aiohttp.ClientSession(headers=AUTH) as http:
            async with http.get(f"{base}/ext/thunderbird") as response:
                assert response.status == 404
            health = daemon.store.get("health")
            assert health is not None and health.data is not None
            assert "thunderbird" not in health.data["extensions"]
    finally:
        await daemon.stop()


async def test_daemon_with_mail_section_wires_hub(private_bus: str, tmp_path: Path) -> None:
    daemon = make_daemon(private_bus, tmp_path / "state.db", mail=mail_config())
    assert isinstance(daemon.extensions["thunderbird"], MailHub)
    assert "mail.open" in daemon.registry.names()
