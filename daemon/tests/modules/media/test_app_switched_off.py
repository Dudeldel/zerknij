"""The media module switched off, or without MediaControl: the topic and actions stay off."""

from pathlib import Path

from tests.test_app import NO_BUS, make_daemon, private_bus_platform
from zerknij.app import Daemon
from zerknij.core.topics import TopicStatus

ACTIONS = {"media.play_pause", "media.next", "media.previous"}


def disabled_reason(daemon: Daemon, topic: str) -> str | None:
    state = daemon.store.get(topic)
    assert state is not None
    if state.status != TopicStatus.DISABLED:
        return None
    assert state.error is not None
    return state.error.message


def test_media_switched_off_keeps_the_topic_and_actions_off(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", media={"enabled": False})
    try:
        assert disabled_reason(daemon, "media") == "Wyłączony w config.yaml (enabled: false)"
        assert not ACTIONS & set(daemon.registry.names())
        assert disabled_reason(daemon, "mic") is None
    finally:
        daemon.db.close()


def test_platform_without_media_control_disables_the_topic_and_the_daemon_starts(
    private_bus: str, tmp_path: Path
) -> None:
    daemon = make_daemon(
        private_bus, tmp_path / "state.db", platform=private_bus_platform(private_bus, media=None)
    )
    try:
        assert disabled_reason(daemon, "media") == (
            "Wymaga MediaControl, niedostępne na tej platformie"
        )
        assert not ACTIONS & set(daemon.registry.names())
        assert disabled_reason(daemon, "mic") is None
    finally:
        daemon.db.close()
