"""`browser: {enabled: false}` or `google: {enabled: false}`: the Google module does not run."""

from pathlib import Path

import pytest

from tests.helpers.texts import pl
from tests.modules.google.test_app import google_sections
from tests.test_app import NO_BUS, RecordingFactory, make_daemon
from zerknij.core.topics import TopicStatus

pytestmark = pytest.mark.linux_only

SERVICE_REASON = "Wymaga UrlOpener z modułu browser, który jest wyłączony"
SWITCHED_OFF_REASON = "Wyłączony w config.yaml (enabled: false)"
GOOGLE_TOPICS = ("calendar", "chat", "tasks")
GOOGLE_ACTIONS = {"chat.open", "tasks.complete", "tasks.uncomplete", "meet.join"}


def test_without_the_browser_google_is_disabled_with_the_service_reason(tmp_path: Path) -> None:
    factory = RecordingFactory()
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        browser={"enabled": False},
        http_factory=factory,
        **google_sections(),
    )
    try:
        disabled = {d.module.id: d for d in daemon.resolution.disabled}
        assert pl(disabled["google"].reason) == SERVICE_REASON
        assert disabled["google"].ok is False
        for topic in GOOGLE_TOPICS:
            state = daemon.store.get(topic)
            assert state is not None and state.status == TopicStatus.DISABLED
            assert state.error is not None and state.error.message == SERVICE_REASON
        assert not GOOGLE_ACTIONS & set(daemon.registry.names())
        with pytest.raises(KeyError):
            daemon.module("google")
        assert len(factory.clients) == 2  # Claude limits and cover art, no Google client
    finally:
        daemon.db.close()


def test_google_switched_off_disables_its_topics(tmp_path: Path) -> None:
    sections = google_sections()
    sections["google"] = {**sections["google"], "enabled": False}
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", **sections)
    try:
        disabled = {d.module.id: d for d in daemon.resolution.disabled}
        assert pl(disabled["google"].reason) == SWITCHED_OFF_REASON
        assert disabled["google"].ok is True
        for topic in GOOGLE_TOPICS:
            state = daemon.store.get(topic)
            assert state is not None and state.status == TopicStatus.DISABLED
            assert state.error is not None and state.error.message == SWITCHED_OFF_REASON
        assert not GOOGLE_ACTIONS & set(daemon.registry.names())
    finally:
        daemon.db.close()
