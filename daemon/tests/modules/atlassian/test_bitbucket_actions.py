"""Bitbucket actions `bitbucket.open` and `branch.open_pr` (spec §9, §10.3)."""

import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from tests.helpers.bitbucket_fixtures import CREDENTIALS, WORKSPACE, pr_page, pull_request
from tests.helpers.clock import FakeClock
from tests.helpers.opener import RecordingOpener
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.db import Database
from zerknij.core.store import StateStore
from zerknij.core.topics import ErrorKind
from zerknij.modules.atlassian.bitbucket import (
    API,
    BitbucketClient,
    BitbucketData,
    BitbucketReview,
    register_bitbucket_actions,
)
from zerknij.platform.launcher import LaunchError

IDENTITY = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
ALPHA_PULLS = f"{API}/repositories/{WORKSPACE}/alpha/pullrequests"
ORIGIN = "git@bitbucket.org:demo-ws/alpha.git"
BAD_IDS = [
    "alpha#7/../x",
    "../alpha#7",
    "alpha",
    "alpha#",
    "#7",
    "alpha#7\n",
    "alpha#٣",
    "alpha#12345678901",
    "alpha#7?x=1",
    "alpha/beta#7",
    "",
    "alpha # 7",
]


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *IDENTITY, "-C", str(repo), *args], check=True, capture_output=True)


def make_repo(tmp_path: Path, branch: str, *, origin: str | None = ORIGIN) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", branch)
    if origin is not None:
        git(repo, "remote", "add", "origin", origin)
    return repo


def review(repo: str, number: int) -> BitbucketReview:
    return BitbucketReview(
        id=f"{repo}#{number}",
        repo=repo,
        number=number,
        title=f"Tytuł PR {number}",
        author="Autor Testowy",
        source_branch="feature/x",
        destination_branch="main",
        url=f"https://bitbucket.org/demo-ws/{repo}/pull-requests/{number}",
        created_at=datetime(2026, 9, 28, 7, 30, tzinfo=UTC),
        updated_at=datetime(2026, 9, 29, 8, 0, tzinfo=UTC),
        draft=False,
        my_state="none",
        approvals=0,
        reviewers_count=1,
        comment_count=0,
    )


@dataclass
class Env:
    registry: ActionRegistry
    opener: RecordingOpener
    store: StateStore


Build = Callable[..., Env]


@pytest.fixture
def build() -> Build:
    def make(*, dev_repo: Path | None = None, reviews: list[BitbucketReview] | None = None) -> Env:
        store = StateStore(Database(None), FakeClock())
        store.register("bitbucket")
        if reviews is not None:
            store.publish("bitbucket", BitbucketData(reviews=reviews))
        registry = ActionRegistry()
        opener = RecordingOpener()
        register_bitbucket_actions(
            registry,
            client=BitbucketClient(httpx.AsyncClient(), credentials=CREDENTIALS),
            store=store,
            dev_repo=dev_repo,
            opener=opener,
        )
        return Env(registry, opener, store)

    return make


async def invoke(env: Env, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return await env.registry.invoke(name, params or {}, active=True)


async def error_of(env: Env, name: str, params: dict[str, Any] | None = None) -> ActionError:
    with pytest.raises(ActionError) as excinfo:
        await invoke(env, name, params)
    return excinfo.value


def test_registers_two_actions(build: Build) -> None:
    assert build().registry.names() == ["bitbucket.open", "branch.open_pr"]


# bitbucket.open


async def test_open_uses_url_from_topic(build: Build) -> None:
    env = build(reviews=[review("alpha", 7), review("beta", 8)])
    assert await invoke(env, "bitbucket.open", {"id": "alpha#7"}) == {}
    assert env.opener.urls == ["https://bitbucket.org/demo-ws/alpha/pull-requests/7"]


async def test_open_works_for_stale_topic(build: Build) -> None:
    env = build(reviews=[review("alpha", 7)])
    env.store.fail("bitbucket", ErrorKind.NETWORK, "Bitbucket: brak połączenia")
    state = env.store.get("bitbucket")
    assert state is not None and state.status == "stale"
    await invoke(env, "bitbucket.open", {"id": "alpha#7"})
    assert env.opener.urls == ["https://bitbucket.org/demo-ws/alpha/pull-requests/7"]


async def test_open_unknown_pr_is_not_found(build: Build) -> None:
    env = build(reviews=[review("alpha", 7)])
    error = await error_of(env, "bitbucket.open", {"id": "alpha#999"})
    assert (error.code, error.message) == ("not_found", "Nie ma PR alpha#999 w temacie bitbucket")
    assert env.opener.urls == []


async def test_open_topic_without_data_is_not_found(build: Build) -> None:
    env = build()  # topic in `error` state, no data
    error = await error_of(env, "bitbucket.open", {"id": "alpha#7"})
    assert error.code == "not_found"
    assert env.opener.urls == []


async def test_open_unregistered_topic_is_not_found(build: Build) -> None:
    env = build(reviews=[review("alpha", 7)])
    env.store._states.pop("bitbucket")
    assert (await error_of(env, "bitbucket.open", {"id": "alpha#7"})).code == "not_found"


async def test_open_launch_error_is_failed(build: Build) -> None:
    env = build(reviews=[review("alpha", 7)])
    env.opener.error = LaunchError("Chrome nie wystartował")
    error = await error_of(env, "bitbucket.open", {"id": "alpha#7"})
    assert (error.code, error.message) == ("failed", "Chrome nie wystartował")


@pytest.mark.parametrize("pr_id", BAD_IDS)
async def test_open_bad_id_is_invalid_params(build: Build, pr_id: str) -> None:
    env = build(reviews=[review("alpha", 7)])
    assert (await error_of(env, "bitbucket.open", {"id": pr_id})).code == "invalid_params"
    assert env.opener.urls == []


@pytest.mark.parametrize("params", [{}, {"id": "alpha#7", "url": "https://x.invalid"}, {"id": 7}])
async def test_open_params_are_strict(build: Build, params: dict[str, Any]) -> None:
    env = build(reviews=[review("alpha", 7)])
    assert (await error_of(env, "bitbucket.open", params)).code == "invalid_params"
    assert env.opener.urls == []


# branch.open_pr


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_pr_opens_existing_pr(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    route = respx_mock.get(ALPHA_PULLS).mock(
        return_value=httpx.Response(200, json=pr_page([pull_request(42), pull_request(43)]))
    )
    env = build(dev_repo=make_repo(tmp_path, "DEMO-101-opis"))
    assert await invoke(env, "branch.open_pr") == {"id": "alpha#42"}
    assert env.opener.urls == ["https://bitbucket.org/demo-ws/alpha/pull-requests/42"]
    assert route.calls.last.request.url.params["q"] == (
        'source.branch.name="DEMO-101-opis" AND state="OPEN"'
    )


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_pr_without_pr_opens_new_pr_page(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    respx_mock.get(ALPHA_PULLS).mock(return_value=httpx.Response(200, json=pr_page([])))
    env = build(dev_repo=make_repo(tmp_path, "DEMO-101-opis"))
    assert await invoke(env, "branch.open_pr") == {"id": None}
    assert env.opener.urls == [
        "https://bitbucket.org/demo-ws/alpha/pull-requests/new?source=DEMO-101-opis"
    ]


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_pr_encodes_slash_in_branch(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    respx_mock.get(ALPHA_PULLS).mock(return_value=httpx.Response(200, json=pr_page([])))
    env = build(dev_repo=make_repo(tmp_path, "feature/DEMO-1-x"))
    await invoke(env, "branch.open_pr")
    assert env.opener.urls == [
        "https://bitbucket.org/demo-ws/alpha/pull-requests/new?source=feature%2FDEMO-1-x"
    ]


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_pr_escapes_quote_in_query(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    route = respx_mock.get(ALPHA_PULLS).mock(return_value=httpx.Response(200, json=pr_page([])))
    env = build(dev_repo=make_repo(tmp_path, 'DEMO-1-a"b'))
    await invoke(env, "branch.open_pr")
    assert route.calls.last.request.url.params["q"] == (
        'source.branch.name="DEMO-1-a\\"b" AND state="OPEN"'
    )


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_pr_foreign_origin_is_unavailable_without_request(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    env = build(dev_repo=make_repo(tmp_path, "DEMO-1-x", origin="git@github.com:demo-ws/alpha.git"))
    assert (await error_of(env, "branch.open_pr")).code == "unavailable"
    assert len(respx_mock.calls) == 0
    assert env.opener.urls == []


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_pr_detached_head_is_unavailable(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path, "main")
    git(repo, "commit", "--allow-empty", "-m", "x")
    git(repo, "checkout", "--detach")
    env = build(dev_repo=repo)
    assert (await error_of(env, "branch.open_pr")).code == "unavailable"
    assert len(respx_mock.calls) == 0


async def test_open_pr_without_dev_repo_is_unavailable(build: Build) -> None:
    assert (await error_of(build(dev_repo=None), "branch.open_pr")).code == "unavailable"


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_pr_missing_repo_is_not_found(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    respx_mock.get(ALPHA_PULLS).mock(return_value=httpx.Response(404, text="SEKRET"))
    env = build(dev_repo=make_repo(tmp_path, "DEMO-1-x"))
    error = await error_of(env, "branch.open_pr")
    assert error.code == "not_found"
    assert error.message == "Bitbucket: nie ma repo demo-ws/alpha albo brak do niego dostępu"
    assert env.opener.urls == []


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_pr_server_error_is_failed_without_body(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    respx_mock.get(ALPHA_PULLS).mock(return_value=httpx.Response(503, text="SEKRET"))
    env = build(dev_repo=make_repo(tmp_path, "DEMO-1-x"))
    error = await error_of(env, "branch.open_pr")
    assert (error.code, error.message) == ("failed", "Bitbucket demo-ws/alpha: HTTP 503")
    assert env.opener.urls == []


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_pr_launch_error_is_failed(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    respx_mock.get(ALPHA_PULLS).mock(return_value=httpx.Response(200, json=pr_page([])))
    env = build(dev_repo=make_repo(tmp_path, "DEMO-1-x"))
    env.opener.error = LaunchError("Chrome nie wystartował")
    error = await error_of(env, "branch.open_pr")
    assert (error.code, error.message) == ("failed", "Chrome nie wystartował")


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_pr_odd_shape_is_failed(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    respx_mock.get(ALPHA_PULLS).mock(
        return_value=httpx.Response(200, json={"values": [{"title": "SEKRET"}]})
    )
    env = build(dev_repo=make_repo(tmp_path, "DEMO-1-x"))
    error = await error_of(env, "branch.open_pr")
    assert error.code == "failed"
    assert "nieoczekiwany kształt" in error.message
    assert "SEKRET" not in error.message


async def test_open_pr_params_are_strict(build: Build) -> None:
    assert (await error_of(build(), "branch.open_pr", {"branch": "x"})).code == "invalid_params"
