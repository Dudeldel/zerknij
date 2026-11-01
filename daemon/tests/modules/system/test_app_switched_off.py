"""The system module switched off, or without SystemStats: the topic stays off."""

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


def test_system_switched_off_keeps_the_topic_off(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", system={"enabled": False})
    try:
        assert disabled_reason(daemon, "system") == "Wyłączony w config.yaml (enabled: false)"
        assert daemon.store.is_volatile("system")
        assert disabled_reason(daemon, "mic") is None
    finally:
        daemon.db.close()


def test_platform_without_system_stats_disables_the_topic_and_the_daemon_starts(
    private_bus: str, tmp_path: Path
) -> None:
    daemon = make_daemon(
        private_bus, tmp_path / "state.db", platform=private_bus_platform(private_bus, stats=None)
    )
    try:
        assert disabled_reason(daemon, "system") == (
            "Wymaga SystemStats, niedostępne na tej platformie"
        )
        assert daemon.store.is_volatile("system")
        assert disabled_reason(daemon, "media") is None
    finally:
        daemon.db.close()
