"""The `layout` topic in the assembled daemon (layouts spec §7)."""

from pathlib import Path
from typing import Any, get_args

import pytest
from structlog.testing import capture_logs

from tests.helpers.wait import wait_until
from tests.test_app import NO_BUS, WEATHER, make_daemon
from zerknij.app import Daemon
from zerknij.core.topics import TopicStatus
from zerknij.layout.config import BAR_COUNTERS
from zerknij.layout.defaults import BAR_TOPICS, DEFAULT_SCREENS
from zerknij.layout.model import BarKind, LayoutData

pytestmark = pytest.mark.linux_only

# One screen of the config's own: weather and the CPU gauge.
OWN_LAYOUT = {
    "bar": [],
    "screens": [
        {
            "name": "Moje",
            "icon": "bolt",
            "widgets": [
                {"type": "weather_now", "at": [0, 0], "size": [3, 2]},
                {"type": "cpu", "at": [3, 0], "size": [3, 2]},
            ],
        }
    ],
}


async def layout_of(daemon: Daemon) -> LayoutData:
    """Runs the sources until the `layout` topic has data, then stops them."""
    daemon.supervisor.start()
    try:
        await wait_until(
            lambda: (
                (state := daemon.store.get("layout")) is not None and state.status == TopicStatus.OK
            )
        )
    finally:
        await daemon.supervisor.stop()
    state = daemon.store.get("layout")
    assert state is not None and state.data is not None
    return LayoutData.model_validate(state.data)


async def test_daemon_publishes_layout(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", weather=WEATHER)
    try:
        data = await layout_of(daemon)
        enabled = {
            name
            for name in daemon.store.names()
            if (state := daemon.store.get(name)) is not None
            and state.status != TopicStatus.DISABLED
        }
    finally:
        daemon.db.close()
    # Seven screens minus the modules the test config leaves off: a screen with no available
    # widget is not there, and every shown widget reads an enabled topic.
    assert 0 < len(data.screens) < len(DEFAULT_SCREENS)
    assert data.screens[0].name == "Start"
    for screen in data.screens:
        for widget in screen.widgets:
            assert widget.available
            assert enabled & set(widget.topics)
    assert set(data.topics) <= enabled
    assert "weather" in data.topics
    assert "layout" not in data.topics


async def test_layout_from_config(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", weather=WEATHER, layout=OWN_LAYOUT)
    try:
        data = await layout_of(daemon)
    finally:
        daemon.db.close()
    assert [screen.name for screen in data.screens] == ["Moje"]
    assert [(w.type, w.available) for w in data.screens[0].widgets] == [
        ("weather_now", True),
        ("cpu", True),
    ]
    assert data.bar == []


async def test_layout_marks_disabled_module_widget(tmp_path: Path) -> None:
    # No `weather` section: the module is disabled, its widget stays and says why.
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", layout=OWN_LAYOUT)
    try:
        data = await layout_of(daemon)
        weather = daemon.store.get("weather")
    finally:
        daemon.db.close()
    assert weather is not None and weather.status == TopicStatus.DISABLED
    widget = data.screens[0].widgets[0]
    assert (widget.type, widget.available, widget.reason) == ("weather_now", False, "module_off")
    assert "weather" not in data.topics


async def test_layout_visible_when_locked(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", weather=WEATHER)
    try:
        await layout_of(daemon)
        state = daemon.store.get("layout")
        assert state is not None
        projected = daemon.gate.project_topic("layout", state, active=False)
    finally:
        daemon.db.close()
    assert projected.status == TopicStatus.OK
    assert projected.data == state.data


async def test_layout_not_persisted(tmp_path: Path) -> None:
    db_path = tmp_path / "state.db"
    first = make_daemon(NO_BUS, db_path, weather=WEATHER)
    try:
        await layout_of(first)
        assert first.store.is_volatile("layout")
        assert "layout" not in first.db.load_topics()
    finally:
        first.db.close()
    second = make_daemon(NO_BUS, db_path, weather=WEATHER)
    try:
        second.store.restore()
        state = second.store.get("layout")
    finally:
        second.db.close()
    assert state is not None
    assert (state.status, state.data) == (TopicStatus.ERROR, None)


async def test_resolve_failure_publishes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: Any, **kwargs: Any) -> LayoutData:
        raise RuntimeError("secret detail")

    monkeypatch.setattr("zerknij.layout.source.resolve", broken)
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        with capture_logs() as logs:
            daemon.supervisor.start()
            try:
                await wait_until(lambda: any(entry["event"] == "layout_failed" for entry in logs))
            finally:
                await daemon.supervisor.stop()
        state = daemon.store.get("layout")
    finally:
        daemon.db.close()
    failed = [entry for entry in logs if entry["event"] == "layout_failed"]
    # Once: a bug does not turn into a retry loop; the exception class only.
    assert len(failed) == 1
    assert failed[0]["error"] == "RuntimeError"
    assert "secret detail" not in str(failed)
    assert state is not None
    assert (state.status, state.data) == (TopicStatus.ERROR, None)


def test_bar_topics_match_bar_counters() -> None:
    assert tuple(BAR_TOPICS) == BAR_COUNTERS
    assert set(get_args(BarKind)) == {*BAR_COUNTERS, "counter"}
