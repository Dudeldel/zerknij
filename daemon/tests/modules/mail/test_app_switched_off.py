"""The mail module switched off, or without what it requires: the hub and the action stay off."""

from pathlib import Path

import pytest

from tests.helpers.mail import mail_config
from tests.test_app import NO_BUS, make_daemon
from zerknij.app import Daemon
from zerknij.core.topics import TopicStatus

pytestmark = pytest.mark.linux_only

OFF = {"enabled": False}


def disabled_reason(daemon: Daemon, topic: str) -> str | None:
    state = daemon.store.get(topic)
    assert state is not None
    if state.status != TopicStatus.DISABLED:
        return None
    assert state.error is not None
    return state.error.message


def test_mail_switched_off_keeps_the_hub_and_the_action_off(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", mail=OFF)
    try:
        assert disabled_reason(daemon, "mail") == "Wyłączony w config.yaml (enabled: false)"
        assert "thunderbird" not in daemon.extensions
        assert "mail.open" not in daemon.registry.names()
    finally:
        daemon.db.close()


def test_mail_with_the_browser_switched_off_reports_the_service_reason(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", browser=OFF, mail=mail_config())
    try:
        assert disabled_reason(daemon, "mail") == (
            "Wymaga UrlOpener z modułu browser, który jest wyłączony"
        )
        assert "thunderbird" not in daemon.extensions
        assert "mail.open" not in daemon.registry.names()
    finally:
        daemon.db.close()


def test_mail_without_its_section_reports_the_missing_section(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        assert disabled_reason(daemon, "mail") == "Brak sekcji mail w config.yaml"
        assert "thunderbird" not in daemon.extensions
        assert "mail.open" not in daemon.registry.names()
    finally:
        daemon.db.close()
