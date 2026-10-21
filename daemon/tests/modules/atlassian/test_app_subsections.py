"""One part of the `atlassian` section configured: the other topic is disabled with the
subsection's reason, and the services say what is there.
"""

from pathlib import Path

import pytest

from tests.helpers.bitbucket_fixtures import CREDENTIALS as BITBUCKET_CREDENTIALS
from tests.helpers.bitbucket_fixtures import bitbucket_config
from tests.helpers.config import make_secrets
from tests.helpers.jira_fixtures import CREDENTIALS as JIRA_CREDENTIALS
from tests.helpers.jira_fixtures import SITE, jira_config
from tests.test_app import NO_BUS, make_daemon
from zerknij.app import Daemon
from zerknij.contracts.atlassian import BRANCH_INFO, JIRA_SEARCH
from zerknij.core.topics import TopicStatus

pytestmark = pytest.mark.linux_only

BRANCH_ACTIONS = {"branch.open_ticket", "branch.open_pr"}


def disabled_reason(daemon: Daemon, topic: str) -> str | None:
    state = daemon.store.get(topic)
    assert state is not None
    if state.status != TopicStatus.DISABLED:
        return None
    assert state.error is not None
    return state.error.message


def registered_branch_actions(daemon: Daemon) -> set[str]:
    return {name for name in daemon.registry.names() if name.startswith("branch.")}


def test_jira_only(tmp_path: Path) -> None:
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        jira=jira_config(),
        secrets=make_secrets(jira=JIRA_CREDENTIALS),
    )
    try:
        assert disabled_reason(daemon, "jira") is None
        assert (
            disabled_reason(daemon, "bitbucket") == "Brak sekcji atlassian.bitbucket w config.yaml"
        )
        assert "bitbucket" not in daemon.supervisor.topics()
        branch = daemon.services[BRANCH_INFO]
        assert branch.branch_actions() == {"branch.open_ticket"}
        assert registered_branch_actions(daemon) == branch.branch_actions()
        search = daemon.services[JIRA_SEARCH]
        assert search.available is True
        assert search.site == SITE
    finally:
        daemon.db.close()


def test_bitbucket_only(tmp_path: Path) -> None:
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        bitbucket=bitbucket_config(),
        secrets=make_secrets(bitbucket=BITBUCKET_CREDENTIALS),
    )
    try:
        assert disabled_reason(daemon, "jira") == "Brak sekcji atlassian.jira w config.yaml"
        assert disabled_reason(daemon, "bitbucket") is None
        assert "jira" not in daemon.supervisor.topics()
        branch = daemon.services[BRANCH_INFO]
        assert branch.branch_actions() == {"branch.open_pr"}
        assert registered_branch_actions(daemon) == branch.branch_actions()
        search = daemon.services[JIRA_SEARCH]
        assert search.available is False
        assert search.site is None
    finally:
        daemon.db.close()


def test_both_parts_give_both_branch_actions(tmp_path: Path) -> None:
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        jira=jira_config(),
        bitbucket=bitbucket_config(),
        secrets=make_secrets(jira=JIRA_CREDENTIALS, bitbucket=BITBUCKET_CREDENTIALS),
    )
    try:
        assert daemon.services[BRANCH_INFO].branch_actions() == BRANCH_ACTIONS
        assert registered_branch_actions(daemon) == BRANCH_ACTIONS
    finally:
        daemon.db.close()


def test_dev_repo_only_runs_the_module_without_topics(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", dev_repo=tmp_path)
    try:
        assert "atlassian" in [m.id for m in daemon.resolution.enabled]
        assert disabled_reason(daemon, "jira") == "Brak sekcji atlassian.jira w config.yaml"
        assert (
            disabled_reason(daemon, "bitbucket") == "Brak sekcji atlassian.bitbucket w config.yaml"
        )
        assert daemon.services[BRANCH_INFO].branch_actions() == frozenset()
        assert registered_branch_actions(daemon) == set()
        assert daemon.services[JIRA_SEARCH].available is False
    finally:
        daemon.db.close()


@pytest.mark.parametrize(
    ("branch", "ticket"),
    [("DEMO-12-opis", "DEMO-12"), ("feature/DEMO-12", None), ("main", None)],
)
def test_branch_info_uses_the_configured_pattern(
    tmp_path: Path, branch: str, ticket: str | None
) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", dev_repo=tmp_path)
    try:
        info = daemon.services[BRANCH_INFO]
        assert info.pattern.pattern == r"^([A-Z][A-Z0-9]+-\d+)"
        assert info.ticket_from_branch(branch) == ticket
    finally:
        daemon.db.close()
