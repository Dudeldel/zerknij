"""Daemon z tematem `system` (D2): kolejność tematów, temat ulotny, odczyt drzewa strażnika."""

from pathlib import Path

from deskstation.core.topics import TopicStatus
from tests.helpers.wait import wait_until
from tests.test_app import NO_BUS, make_daemon, status


async def test_daemon_registers_and_publishes_system(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    names = daemon.store.names()
    assert names.index("mic") + 1 == names.index("system") == names.index("macros") - 1
    assert daemon.store.is_volatile("system")
    assert not daemon.store.is_volatile("mic")
    await daemon.start()
    try:
        await wait_until(lambda: status(daemon, "system") == TopicStatus.OK, timeout=3)
        state = daemon.store.get("system")
        assert state is not None and state.data is not None
        assert state.data["memory"]["pct"] == 50  # `minimal_tree`: 500 z 1000 kB
        assert state.data["cpu"]["pct"] is None  # pierwsza próbka
        assert state.data["temperature"] is None
        assert "system" not in daemon.db.load_topics()  # temat ulotny nie trafia do SQLite
    finally:
        await daemon.stop()
