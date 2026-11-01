"""The discord module switched off, without a section, or without NotificationMonitor."""

from pathlib import Path

import pytest

from tests.test_app import NO_BUS, make_daemon, private_bus_platform
from zerknij.app import Daemon
from zerknij.core.topics import TopicStatus

pytestmark = pytest.mark.linux_only


def disabled_reason(daemon: Daemon, topic: str) -> str | None:
    state = daemon.store.get(topic)
    assert state is not None
    if state.status != TopicStatus.DISABLED:
        return None
    assert state.error is not None
    return state.error.message


def test_discord_switched_off_keeps_the_topic_and_action_off(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", discord={"enabled": False})
    try:
        assert disabled_reason(daemon, "discord") == "Wyłączony w config.yaml (enabled: false)"
        assert "discord.open" not in daemon.registry.names()
        assert disabled_reason(daemon, "system") is None
    finally:
        daemon.db.close()


def test_without_section_the_action_is_not_registered(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        assert disabled_reason(daemon, "discord") == "Brak sekcji discord w config.yaml"
        assert "discord.open" not in daemon.registry.names()
    finally:
        daemon.db.close()


def test_platform_without_notification_monitor_disables_the_topic_and_the_daemon_starts(
    private_bus: str, tmp_path: Path
) -> None:
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        discord={},
        platform=private_bus_platform(private_bus, notifications=None),
    )
    try:
        assert disabled_reason(daemon, "discord") == (
            "Wymaga NotificationMonitor, niedostępne na tej platformie"
        )
        assert "discord.open" not in daemon.registry.names()
        assert disabled_reason(daemon, "system") is None
    finally:
        daemon.db.close()
