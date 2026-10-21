"""`match` passed to the opener by the open actions (M4, decision 1)."""

import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from tests.helpers.bitbucket_fixtures import CREDENTIALS, WORKSPACE, pr_page, pull_request
from tests.helpers.clock import FakeClock
from tests.helpers.jira_fixtures import SITE, jira_config
from tests.helpers.opener import RecordingOpener
from zerknij.core.actions import ActionRegistry
from zerknij.core.db import Database
from zerknij.core.events import EventBus
from zerknij.core.store import StateStore
from zerknij.core.supervisor import Supervisor
from zerknij.modules.atlassian.bitbucket import (
    API,
    BitbucketClient,
    new_pr_url,
    register_bitbucket_actions,
)
from zerknij.modules.atlassian.config import BranchConfig
from zerknij.modules.atlassian.jira import JiraClient, issue_url, register_jira_actions

IDENTITY = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
ALPHA_PULLS = f"{API}/repositories/{WORKSPACE}/alpha/pullrequests"
ORIGIN = "git@bitbucket.org:demo-ws/alpha.git"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *IDENTITY, "-C", str(repo), *args], check=True, capture_output=True)


def make_repo(tmp_path: Path, branch: str) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", branch)
    git(repo, "remote", "add", "origin", ORIGIN)
    return repo


def bitbucket_env(tmp_path: Path, branch: str) -> tuple[ActionRegistry, RecordingOpener]:
    store = StateStore(Database(None), FakeClock())
    store.register("bitbucket")
    registry = ActionRegistry()
    opener = RecordingOpener()
    register_bitbucket_actions(
        registry,
        client=BitbucketClient(httpx.AsyncClient(), credentials=CREDENTIALS),
        store=store,
        dev_repo=make_repo(tmp_path, branch),
        opener=opener,
    )
    return registry, opener


async def invoke(registry: ActionRegistry, name: str, params: dict[str, Any] | None = None) -> None:
    await registry.invoke(name, params or {}, active=True)


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
@respx.mock
async def test_open_pr_without_pr_uses_full_new_pr_url_as_match(tmp_path: Path) -> None:
    respx.get(ALPHA_PULLS).mock(return_value=httpx.Response(200, json=pr_page([])))
    registry, opener = bitbucket_env(tmp_path, "DEMO-101-opis")
    await invoke(registry, "branch.open_pr")
    expected = new_pr_url(WORKSPACE, "alpha", "DEMO-101-opis")
    assert opener.urls == [expected]
    assert opener.matches == [expected]


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
@respx.mock
async def test_open_pr_existing_pr_uses_default_match(tmp_path: Path) -> None:
    respx.get(ALPHA_PULLS).mock(return_value=httpx.Response(200, json=pr_page([pull_request(7)])))
    registry, opener = bitbucket_env(tmp_path, "DEMO-101-opis")
    await invoke(registry, "branch.open_pr")
    assert opener.matches == [None]


async def test_bitbucket_open_uses_default_match() -> None:
    from tests.modules.atlassian.test_bitbucket_actions import review
    from zerknij.modules.atlassian.bitbucket import BitbucketData

    store = StateStore(Database(None), FakeClock())
    store.register("bitbucket")
    store.publish("bitbucket", BitbucketData(reviews=[review("alpha", 7)]))
    registry = ActionRegistry()
    opener = RecordingOpener()
    register_bitbucket_actions(
        registry,
        client=BitbucketClient(httpx.AsyncClient(), credentials=CREDENTIALS),
        store=store,
        dev_repo=None,
        opener=opener,
    )
    await invoke(registry, "bitbucket.open", {"id": "alpha#7"})
    assert opener.matches == [None]


async def test_jira_open_uses_default_match() -> None:
    clock = FakeClock()
    supervisor = Supervisor(StateStore(Database(None), clock), EventBus(clock), clock)
    registry = ActionRegistry()
    opener = RecordingOpener()
    register_jira_actions(
        registry,
        client=JiraClient(httpx.AsyncClient(), api_url=SITE, credentials=CREDENTIALS),
        config=jira_config(),
        branch=BranchConfig(),
        dev_repo=None,
        opener=opener,
        supervisor=supervisor,
    )
    await invoke(registry, "jira.open", {"key": "DEMO-101"})
    assert opener.urls == [issue_url(SITE, "DEMO-101")]
    assert opener.matches == [None]
