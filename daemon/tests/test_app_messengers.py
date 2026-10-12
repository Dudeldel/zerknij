"""The `messengers` topic and the `messengers.open` action in the daemon (M4, §7.10, §9)."""

from pathlib import Path

from tests.test_app import NO_BUS, make_daemon
from zerknij.api.schema import TOPIC_MODELS
from zerknij.sources.messengers import MessengersData


def test_topic_before_health_and_action_registered(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        names = daemon.store.names()
        # After messengers come discord and mail (M5), and later stages add topics before health.
        assert names[names.index("messengers") + 1 : names.index("messengers") + 3] == [
            "discord",
            "mail",
        ]
        assert names[-1] == "health"
        assert "messengers.open" in daemon.registry.names()
    finally:
        daemon.db.close()


def test_schema_has_messengers_model() -> None:
    assert TOPIC_MODELS["messengers"] is MessengersData
