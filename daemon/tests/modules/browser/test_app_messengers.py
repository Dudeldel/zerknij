"""The `messengers` topic and the `messengers.open` action in the daemon (M4, §7.10, §9)."""

from pathlib import Path

from tests.test_app import NO_BUS, make_daemon
from zerknij.api.schema import TOPIC_MODELS
from zerknij.modules.browser.messengers import MessengersData


def test_topic_before_health_and_action_registered(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        names = daemon.store.names()
        # Module topics before the hand-wired ones: the disabled modules' first (weather,
        # atlassian, google, mail and discord, without their sections), then the built ones
        # (browser).
        assert names[names.index("weather") + 1 : names.index("weather") + 9] == [
            "jira",
            "bitbucket",
            "calendar",
            "chat",
            "tasks",
            "mail",
            "discord",
            "messengers",
        ]
        assert names[-1] == "health"
        assert "messengers.open" in daemon.registry.names()
    finally:
        daemon.db.close()


def test_schema_has_messengers_model() -> None:
    assert TOPIC_MODELS["messengers"] is MessengersData
