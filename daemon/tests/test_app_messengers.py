"""Temat `messengers` i akcja `messengers.open` w daemonie (M4, §7.10, §9)."""

from pathlib import Path

from deskstation.api.schema import TOPIC_MODELS
from deskstation.sources.messengers import MessengersData
from tests.test_app import NO_BUS, make_daemon


def test_topic_before_health_and_action_registered(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        names = daemon.store.names()
        # Za messengers discord i mail (M5), a kolejne etapy dopisują tematy przed health.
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
