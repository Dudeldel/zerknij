"""Daemon with the `system` topic (D2): topic order, volatile topic, reading the guard's tree."""

from pathlib import Path

import pytest

from tests.helpers.wait import wait_until
from tests.test_app import NO_BUS, make_daemon, status
from zerknij.core.topics import TopicStatus

pytestmark = pytest.mark.linux_only


async def test_daemon_registers_and_publishes_system(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    names = daemon.store.names()
    assert names.index("mic") < names.index("system") < names.index("macros")
    assert daemon.store.is_volatile("system")
    assert not daemon.store.is_volatile("mic")
    await daemon.start()
    try:
        await wait_until(lambda: status(daemon, "system") == TopicStatus.OK, timeout=3)
        state = daemon.store.get("system")
        assert state is not None and state.data is not None
        assert state.data["memory"]["pct"] == 50  # `minimal_tree`: 500 of 1000 kB
        assert state.data["cpu"]["pct"] is None  # first sample
        assert state.data["temperature"] is None
        assert "system" not in daemon.db.load_topics()  # a volatile topic does not reach SQLite
    finally:
        await daemon.stop()
