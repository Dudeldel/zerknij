"""The `bitbucket` topic in the assembled daemon (spec §4, §7.5)."""

from pathlib import Path

import pytest

from tests.helpers.bitbucket_fixtures import CREDENTIALS, bitbucket_config
from tests.helpers.config import make_secrets
from tests.helpers.jira_fixtures import jira_config
from tests.test_app import NO_BUS, WEATHER, RecordingFactory, make_daemon
from zerknij.app import StartupError
from zerknij.core.topics import TopicStatus
from zerknij.integrations.bitbucket import BitbucketClient
from zerknij.secrets import Secrets


async def test_bitbucket_section_creates_client_and_topic(tmp_path: Path) -> None:
    factory = RecordingFactory()
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        bitbucket=bitbucket_config(),
        secrets=make_secrets(bitbucket=CREDENTIALS),
        http_factory=factory,
    )
    try:
        assert len(factory.clients) == 3  # Bitbucket, Claude limits, cover art; no weather, Jira
        assert isinstance(daemon.bitbucket_client, BitbucketClient)
        assert "bitbucket" in daemon.supervisor.topics()
        state = daemon.store.get("bitbucket")
        assert state is not None and state.status != TopicStatus.DISABLED
    finally:
        await daemon.stop()
    assert factory.clients[0].is_closed


async def test_without_bitbucket_section_topic_is_disabled(tmp_path: Path) -> None:
    factory = RecordingFactory()
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", http_factory=factory)
    try:
        assert daemon.bitbucket_client is None
        state = daemon.store.get("bitbucket")
        assert state is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error is not None
        assert state.error.message == "Brak sekcji bitbucket w config.yaml"
        assert len(factory.clients) == 2  # Claude limits and cover art
    finally:
        await daemon.stop()


def test_bitbucket_section_without_secrets_is_startup_error(tmp_path: Path) -> None:
    with pytest.raises(StartupError, match=r"Brak sekcji atlassian\.bitbucket w secrets\.yaml"):
        make_daemon(NO_BUS, tmp_path / "state.db", bitbucket=bitbucket_config(), secrets=Secrets())


@pytest.mark.parametrize("section", ["jira", "bitbucket"])
def test_missing_secrets_leak_neither_clients_nor_database(tmp_path: Path, section: str) -> None:
    """Secret consistency is checked before opening the database and creating clients."""
    factory = RecordingFactory()
    db_path = tmp_path / "state.db"
    sections = {"jira": jira_config(), "bitbucket": bitbucket_config()}
    secrets = (
        make_secrets(jira=CREDENTIALS)
        if section == "bitbucket"
        else make_secrets(bitbucket=CREDENTIALS)
    )
    with pytest.raises(StartupError, match=f"Brak sekcji atlassian.{section} w secrets.yaml"):
        make_daemon(
            NO_BUS,
            db_path,
            weather=WEATHER,
            http_factory=factory,
            secrets=secrets,
            **{section: sections[section]},
        )
    assert factory.clients == []
    assert not db_path.exists()
