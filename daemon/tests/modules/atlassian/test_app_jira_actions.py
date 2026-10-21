"""Jira actions in the assembled daemon (spec §9)."""

from pathlib import Path

import pytest

from tests.helpers.config import make_secrets
from tests.helpers.jira_fixtures import CREDENTIALS, jira_config
from tests.test_app import NO_BUS, make_daemon

pytestmark = pytest.mark.linux_only

JIRA_ACTIONS = ["branch.open_ticket", "jira.open", "jira.transition", "jira.transitions"]


async def test_jira_section_registers_four_actions(tmp_path: Path) -> None:
    daemon = make_daemon(
        NO_BUS, tmp_path / "state.db", jira=jira_config(), secrets=make_secrets(jira=CREDENTIALS)
    )
    try:
        names = daemon.registry.names()
        assert all(name in names for name in JIRA_ACTIONS)
    finally:
        await daemon.stop()


async def test_without_jira_section_no_jira_actions(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        assert not set(JIRA_ACTIONS) & set(daemon.registry.names())
        assert "source.refresh" in daemon.registry.names()
    finally:
        await daemon.stop()
