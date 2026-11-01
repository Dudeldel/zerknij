"""`browser: {enabled: false}`: the Atlassian module is disabled with the loader's service reason."""

from pathlib import Path

import pytest

from tests.helpers.bitbucket_fixtures import bitbucket_config
from tests.helpers.jira_fixtures import jira_config
from tests.helpers.macros import macro_ids, start_macros
from tests.helpers.texts import pl
from tests.test_app import NO_BUS, RecordingFactory, make_daemon
from zerknij.contracts.atlassian import BRANCH_INFO, JIRA_SEARCH
from zerknij.core.topics import TopicStatus
from zerknij.secrets import Secrets

pytestmark = pytest.mark.linux_only

SERVICE_REASON = "Wymaga UrlOpener z modułu browser, który jest wyłączony"


def test_configured_parts_without_secrets_do_not_stop_the_start(tmp_path: Path) -> None:
    """The module is disabled before it is built, so its missing credentials do not matter."""
    factory = RecordingFactory()
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        browser={"enabled": False},
        jira=jira_config(),
        bitbucket=bitbucket_config(),
        secrets=Secrets(),
        http_factory=factory,
    )
    try:
        disabled = {d.module.id: d for d in daemon.resolution.disabled}
        assert pl(disabled["atlassian"].reason) == SERVICE_REASON
        assert disabled["atlassian"].ok is False
        for topic in ("jira", "bitbucket"):
            state = daemon.store.get(topic)
            assert state is not None and state.status == TopicStatus.DISABLED
            assert state.error is not None and state.error.message == SERVICE_REASON
        assert JIRA_SEARCH not in daemon.services and BRANCH_INFO not in daemon.services
        names = daemon.registry.names()
        assert not {"jira.open", "bitbucket.open", "branch.open_ticket"} & set(names)
        start_macros(daemon)
        assert macro_ids(daemon) == ["settings.open"]  # no branch macros without `BranchInfo`
    finally:
        daemon.db.close()
