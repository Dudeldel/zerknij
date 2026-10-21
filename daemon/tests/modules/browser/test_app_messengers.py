"""The `messengers` topic and the `messengers.open` action in the daemon (M4, §7.10, §9)."""

from pathlib import Path

import pytest

from tests.test_app import NO_BUS, make_daemon, topic_order
from zerknij.api.schema import TOPIC_MODELS
from zerknij.modules.browser.messengers import MessengersData

pytestmark = pytest.mark.linux_only


def test_topic_before_health_and_action_registered(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        names = daemon.store.names()
        # Module topics in registry order (built or disabled), `health` last.
        assert names == topic_order()
        assert "messengers" in names
        assert "messengers.open" in daemon.registry.names()
    finally:
        daemon.db.close()


def test_schema_has_messengers_model() -> None:
    assert TOPIC_MODELS["messengers"] is MessengersData
