"""The mic module switched off, or without Microphone: the topic and actions stay off."""

from pathlib import Path

import pytest

from tests.test_app import NO_BUS, make_daemon, private_bus_platform
from zerknij.app import Daemon
from zerknij.core.topics import TopicStatus

pytestmark = pytest.mark.linux_only

ACTIONS = {"mic.toggle_mute", "mic.set_mute"}


def disabled_reason(daemon: Daemon, topic: str) -> str | None:
    state = daemon.store.get(topic)
    assert state is not None
    if state.status != TopicStatus.DISABLED:
        return None
    assert state.error is not None
    return state.error.message


def test_mic_switched_off_disables_only_the_mic_topic(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", mic={"enabled": False})
    try:
        assert disabled_reason(daemon, "mic") == "Wyłączony w config.yaml (enabled: false)"
        assert not ACTIONS & set(daemon.registry.names())
        assert disabled_reason(daemon, "media") is None
        assert disabled_reason(daemon, "system") is None
    finally:
        daemon.db.close()


def test_platform_without_microphone_disables_the_topic_and_the_daemon_starts(
    private_bus: str, tmp_path: Path
) -> None:
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        platform=private_bus_platform(private_bus, microphone=None),
    )
    try:
        assert disabled_reason(daemon, "mic") == (
            "Wymaga Microphone, niedostępne na tej platformie"
        )
        assert not ACTIONS & set(daemon.registry.names())
        assert disabled_reason(daemon, "media") is None
    finally:
        daemon.db.close()
