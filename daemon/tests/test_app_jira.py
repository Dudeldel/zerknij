"""The `jira` topic in the assembled daemon (spec §4, §7.4)."""

from pathlib import Path

import pytest

from tests.helpers.config import make_secrets
from tests.helpers.jira_fixtures import CREDENTIALS, jira_config
from tests.test_app import NO_BUS, RecordingFactory, make_daemon
from zerknij.app import StartupError
from zerknij.core.topics import TopicStatus
from zerknij.integrations.jira import JiraClient
from zerknij.secrets import Secrets


async def test_jira_section_creates_client_and_topic(tmp_path: Path) -> None:
    factory = RecordingFactory()
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        jira=jira_config(),
        secrets=make_secrets(jira=CREDENTIALS),
        http_factory=factory,
    )
    try:
        assert len(factory.clients) == 3  # Jira, Claude limits and cover art, no weather
        assert isinstance(daemon.jira_client, JiraClient)
        assert "jira" in daemon.supervisor.topics()
        state = daemon.store.get("jira")
        assert state is not None and state.status != TopicStatus.DISABLED
    finally:
        await daemon.stop()
    assert factory.clients[0].is_closed


async def test_without_jira_section_topic_is_disabled(tmp_path: Path) -> None:
    factory = RecordingFactory()
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", http_factory=factory)
    try:
        assert daemon.jira_client is None
        state = daemon.store.get("jira")
        assert state is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error is not None
        assert state.error.message == "Brak sekcji jira w config.yaml"
        assert len(factory.clients) == 2  # Claude limits and cover art
    finally:
        await daemon.stop()


def test_jira_section_without_secrets_is_startup_error(tmp_path: Path) -> None:
    with pytest.raises(StartupError, match=r"Brak sekcji atlassian\.jira w secrets\.yaml"):
        make_daemon(NO_BUS, tmp_path / "state.db", jira=jira_config(), secrets=Secrets())
