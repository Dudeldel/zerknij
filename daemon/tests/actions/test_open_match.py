"""`match` przekazywany do openera przez akcje otwierania (M4, decyzja 1)."""

import subprocess
from pathlib import Path
from typing import Any

import httpx
import respx

from deskstation.actions.bitbucket import register_bitbucket_actions
from deskstation.actions.jira import register_jira_actions
from deskstation.config import BranchConfig
from deskstation.core.actions import ActionRegistry
from deskstation.core.db import Database
from deskstation.core.events import EventBus
from deskstation.core.store import StateStore
from deskstation.core.supervisor import Supervisor
from deskstation.integrations.bitbucket import API, BitbucketClient, new_pr_url
from deskstation.integrations.jira import JiraClient, issue_url
from tests.helpers.bitbucket_fixtures import CREDENTIALS, WORKSPACE, pr_page, pull_request
from tests.helpers.clock import FakeClock
from tests.helpers.jira_fixtures import SITE, jira_config
from tests.helpers.opener import RecordingOpener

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


@respx.mock
async def test_open_pr_without_pr_uses_full_new_pr_url_as_match(tmp_path: Path) -> None:
    respx.get(ALPHA_PULLS).mock(return_value=httpx.Response(200, json=pr_page([])))
    registry, opener = bitbucket_env(tmp_path, "DEMO-101-opis")
    await invoke(registry, "branch.open_pr")
    expected = new_pr_url(WORKSPACE, "alpha", "DEMO-101-opis")
    assert opener.urls == [expected]
    assert opener.matches == [expected]


@respx.mock
async def test_open_pr_existing_pr_uses_default_match(tmp_path: Path) -> None:
    respx.get(ALPHA_PULLS).mock(return_value=httpx.Response(200, json=pr_page([pull_request(7)])))
    registry, opener = bitbucket_env(tmp_path, "DEMO-101-opis")
    await invoke(registry, "branch.open_pr")
    assert opener.matches == [None]


async def test_bitbucket_open_uses_default_match() -> None:
    from deskstation.sources.bitbucket import BitbucketData
    from tests.actions.test_bitbucket_actions import review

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
