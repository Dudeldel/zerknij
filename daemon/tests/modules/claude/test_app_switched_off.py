"""`claude: {enabled: false}`: the Claude module does not run."""

from pathlib import Path

import pytest

from tests.helpers.texts import pl
from tests.test_app import NO_BUS, RecordingFactory, make_daemon
from zerknij.core.topics import TopicStatus

pytestmark = pytest.mark.linux_only

SWITCHED_OFF_REASON = "Wyłączony w config.yaml (enabled: false)"


def test_claude_switched_off_disables_its_topics_route_and_client(tmp_path: Path) -> None:
    factory = RecordingFactory()
    daemon = make_daemon(
        NO_BUS, tmp_path / "state.db", claude={"enabled": False}, http_factory=factory
    )
    try:
        disabled = {d.module.id: d for d in daemon.resolution.disabled}
        assert pl(disabled["claude"].reason) == SWITCHED_OFF_REASON
        assert disabled["claude"].ok is True
        for topic in ("claude_sessions", "claude_usage"):
            state = daemon.store.get(topic)
            assert state is not None and state.status == TopicStatus.DISABLED
            assert state.error is not None and state.error.message == SWITCHED_OFF_REASON
        with pytest.raises(KeyError):
            daemon.module("claude")
        paths = {resource.canonical for resource in daemon.server._runner.app.router.resources()}
        assert "/api/v1/ws" in paths
        assert "/hooks/claude" not in paths
        assert len(factory.clients) == 1  # cover art only, no Claude limits client
        tables = daemon.db.connection.execute("SELECT name FROM sqlite_master").fetchall()
        assert ("claude_sessions",) not in tables
    finally:
        daemon.db.close()
