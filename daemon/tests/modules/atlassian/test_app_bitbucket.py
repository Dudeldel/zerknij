"""The `bitbucket` topic in the assembled daemon (spec §4, §7.5)."""

import sqlite3
from pathlib import Path

import pytest

from tests.helpers.bitbucket_fixtures import CREDENTIALS, bitbucket_config
from tests.helpers.config import make_secrets
from tests.helpers.jira_fixtures import jira_config
from tests.test_app import NO_BUS, WEATHER, RecordingFactory, make_daemon
from zerknij import app
from zerknij.app import ModuleStartupError
from zerknij.contracts.atlassian import BRANCH_INFO
from zerknij.core.db import Database
from zerknij.core.topics import TopicStatus
from zerknij.secrets import Secrets

pytestmark = pytest.mark.linux_only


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
        assert daemon.services[BRANCH_INFO].branch_actions() == {"branch.open_pr"}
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
        assert BRANCH_INFO not in daemon.services  # no `atlassian` section: no module
        state = daemon.store.get("bitbucket")
        assert state is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error is not None
        assert state.error.message == "Brak sekcji atlassian w config.yaml"
        assert len(factory.clients) == 2  # Claude limits and cover art
    finally:
        await daemon.stop()


def test_bitbucket_section_without_secrets_is_startup_error(tmp_path: Path) -> None:
    with pytest.raises(
        ModuleStartupError, match=r"Brak sekcji atlassian\.bitbucket w secrets\.yaml"
    ):
        make_daemon(NO_BUS, tmp_path / "state.db", bitbucket=bitbucket_config(), secrets=Secrets())


@pytest.mark.parametrize("section", ["jira", "bitbucket"])
def test_missing_secrets_leak_neither_clients_nor_database(
    tmp_path: Path, section: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Secret consistency is checked before the module creates its clients; what was built
    before it (weather and claude, which need no opener) and the database are closed.
    """
    opened: list[Database] = []

    class TrackedDatabase(Database):
        def __init__(self, path: Path | None) -> None:
            super().__init__(path)
            opened.append(self)

    monkeypatch.setattr(app, "Database", TrackedDatabase)
    factory = RecordingFactory()
    db_path = tmp_path / "state.db"
    sections = {"jira": jira_config(), "bitbucket": bitbucket_config()}
    secrets = (
        make_secrets(jira=CREDENTIALS)
        if section == "bitbucket"
        else make_secrets(bitbucket=CREDENTIALS)
    )
    with pytest.raises(ModuleStartupError, match=f"Brak sekcji atlassian.{section} w secrets.yaml"):
        make_daemon(
            NO_BUS,
            db_path,
            weather=WEATHER,
            http_factory=factory,
            secrets=secrets,
            **{section: sections[section]},
        )
    weather_client, claude_client = factory.clients  # none from the Atlassian module
    assert weather_client.is_closed and claude_client.is_closed
    (db,) = opened
    with pytest.raises(sqlite3.ProgrammingError):
        db.load_topics()
