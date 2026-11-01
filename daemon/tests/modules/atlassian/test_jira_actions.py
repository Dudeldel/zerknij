"""Jira actions and `branch.open_ticket` (spec §9): parameters, error mapping, no escapes."""

import json
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from aiohttp.test_utils import TestClient

from tests.helpers.clock import FakeClock
from tests.helpers.jira_fixtures import (
    CREDENTIALS,
    GATEWAY,
    SITE,
    jira_config,
    transitions_body,
)
from tests.helpers.opener import RecordingOpener
from tests.helpers.sources import ScriptedSource, Value
from tests.helpers.wait import wait_until
from zerknij.api.clients import ClientHub
from zerknij.api.server import build_app
from zerknij.catalog import full_catalog
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.db import Database
from zerknij.core.events import EventBus
from zerknij.core.privacy import PrivacyGate
from zerknij.core.store import StateStore
from zerknij.core.supervisor import Supervisor
from zerknij.modules.atlassian.config import BranchConfig
from zerknij.modules.atlassian.jira import JiraClient, register_jira_actions
from zerknij.platform.launcher import LaunchError
from zerknij.sources.session_logic import SessionData, SessionStateName

IDENTITY = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
TRANSITIONS = "/rest/api/3/issue/DEMO-101/transitions"
TWO = transitions_body(("31", "Do testów", "To Test"), ("41", "Zamknij", "Closed"))
BAD_KEYS = [
    "DEMO-1/../x",
    "DEMO-1?x=1",
    "demo-1",
    "",
    "@Branch",
    "DEMO-1\n",
    "DEMO-٣",
    "DEMO-" + "9" * 40,
]


def make_repo(tmp_path: Path, branch: str) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-b", branch], check=True, capture_output=True)
    return repo


@dataclass
class Env:
    registry: ActionRegistry
    opener: RecordingOpener
    source: ScriptedSource
    http: httpx.AsyncClient
    supervisor: Supervisor
    clock: FakeClock


Build = Callable[..., Awaitable[Env]]


@pytest.fixture
async def build() -> AsyncIterator[Build]:
    """Environment factory; `dev_repo`, `config` and `api_url` as arguments."""
    cleanup: list[Callable[[], Awaitable[None]]] = []

    async def make(
        *,
        dev_repo: Path | None = None,
        api_url: str = SITE,
        branch: BranchConfig | None = None,
        **config: Any,
    ) -> Env:
        clock = FakeClock()
        supervisor = Supervisor(StateStore(Database(None), clock), EventBus(clock), clock)
        source = ScriptedSource("jira", [Value(n=1)], interval=3600)
        supervisor.add(source)
        http = httpx.AsyncClient()
        registry = ActionRegistry()
        opener = RecordingOpener()
        register_jira_actions(
            registry,
            client=JiraClient(http, api_url=api_url, credentials=CREDENTIALS),
            config=jira_config(**config),
            branch=branch or BranchConfig(),
            dev_repo=dev_repo,
            opener=opener,
            supervisor=supervisor,
        )
        supervisor.start()
        await wait_until(lambda: source.calls == 1)
        cleanup.append(supervisor.stop)
        cleanup.append(http.aclose)
        return Env(registry, opener, source, http, supervisor, clock)

    yield make
    for step in cleanup:
        await step()


async def invoke(env: Env, name: str, params: dict[str, Any]) -> dict[str, Any]:
    return await env.registry.invoke(name, params, active=True)


async def error_of(env: Env, name: str, params: dict[str, Any]) -> ActionError:
    with pytest.raises(ActionError) as excinfo:
        await invoke(env, name, params)
    return excinfo.value


async def test_registers_four_actions(build: Build) -> None:
    env = await build()
    assert env.registry.names() == [
        "branch.open_ticket",
        "jira.open",
        "jira.transition",
        "jira.transitions",
    ]


# jira.open


async def test_open_builds_url_from_site(build: Build) -> None:
    env = await build()
    assert await invoke(env, "jira.open", {"key": "DEMO-101"}) == {}
    assert env.opener.urls == ["https://demo.atlassian.net/browse/DEMO-101"]


async def test_open_uses_site_even_with_gateway_api(build: Build) -> None:
    env = await build(api_url=GATEWAY, api_base=GATEWAY)
    await invoke(env, "jira.open", {"key": "DEMO-101"})
    assert env.opener.urls == [f"{SITE}/browse/DEMO-101"]


async def test_open_does_not_require_ticket_in_topic(build: Build) -> None:
    env = await build()
    await invoke(env, "jira.open", {"key": "ZZZ-9"})
    assert env.opener.urls == [f"{SITE}/browse/ZZZ-9"]


async def test_open_launch_error_is_failed(build: Build) -> None:
    env = await build()
    env.opener.error = LaunchError("Chrome nie wystartował")
    error = await error_of(env, "jira.open", {"key": "DEMO-101"})
    assert (error.code, error.message) == ("failed", "Chrome nie wystartował")


@pytest.mark.parametrize("key", BAD_KEYS)
@pytest.mark.parametrize("action", ["jira.open", "jira.transitions", "jira.transition"])
async def test_bad_key_is_invalid_params_without_any_request(
    respx_mock: respx.MockRouter, build: Build, action: str, key: str
) -> None:
    env = await build()
    params: dict[str, Any] = {"key": key}
    if action == "jira.transition":
        params["transition_id"] = "31"
    error = await error_of(env, action, params)
    assert error.code == "invalid_params"
    assert len(respx_mock.calls) == 0
    assert env.opener.urls == []


async def test_open_key_is_limited_to_32_chars(build: Build) -> None:
    env = await build()
    ok = "A" + "B" * 20 + "-" + "1" * 10  # 32 characters
    await invoke(env, "jira.open", {"key": ok})
    assert env.opener.urls == [f"{SITE}/browse/{ok}"]
    assert (await error_of(env, "jira.open", {"key": ok + "1"})).code == "invalid_params"


@pytest.mark.parametrize(
    ("action", "params"),
    [
        ("jira.open", {}),
        ("jira.open", {"key": "DEMO-1", "x": 1}),
        ("jira.open", {"key": 5}),
        ("jira.transitions", {"key": "DEMO-1", "x": 1}),
        ("jira.transition", {"key": "DEMO-1"}),
        ("jira.transition", {"key": "DEMO-1", "transition_id": "abc"}),
        ("jira.transition", {"key": "DEMO-1", "transition_id": "12345678901"}),
        ("jira.transition", {"key": "DEMO-1", "transition_id": "31\n"}),
        ("jira.transition", {"key": "DEMO-1", "transition_id": "٣١"}),
        ("jira.transition", {"key": "DEMO-1", "transition_id": 31}),
        ("branch.open_ticket", {"key": "DEMO-1"}),
    ],
)
async def test_params_are_strict(build: Build, action: str, params: dict[str, Any]) -> None:
    env = await build()
    assert (await error_of(env, action, params)).code == "invalid_params"


# jira.transitions


async def test_transitions_exact_result(respx_mock: respx.MockRouter, build: Build) -> None:
    respx_mock.get(SITE + TRANSITIONS).mock(return_value=httpx.Response(200, json=TWO))
    env = await build()
    assert await invoke(env, "jira.transitions", {"key": "DEMO-101"}) == {
        "key": "DEMO-101",
        "transitions": [
            {"id": "31", "name": "Do testów", "to_status": "To Test"},
            {"id": "41", "name": "Zamknij", "to_status": "Closed"},
        ],
    }


async def test_transitions_allowed_filters_by_name(
    respx_mock: respx.MockRouter, build: Build
) -> None:
    respx_mock.get(SITE + TRANSITIONS).mock(return_value=httpx.Response(200, json=TWO))
    env = await build(transitions_allowed=["Do testów"])
    result = await invoke(env, "jira.transitions", {"key": "DEMO-101"})
    assert result["transitions"] == [{"id": "31", "name": "Do testów", "to_status": "To Test"}]


async def test_missing_ticket_is_not_found(respx_mock: respx.MockRouter, build: Build) -> None:
    respx_mock.get(SITE + TRANSITIONS).mock(return_value=httpx.Response(404, text="SEKRET"))
    env = await build()
    error = await error_of(env, "jira.transitions", {"key": "DEMO-101"})
    assert error.code == "not_found"
    assert error.message == "Jira: nie ma ticketu DEMO-101 albo brak do niego dostępu"


async def test_server_error_is_failed_without_body(
    respx_mock: respx.MockRouter, build: Build
) -> None:
    respx_mock.get(SITE + TRANSITIONS).mock(return_value=httpx.Response(503, text="SEKRET"))
    env = await build()
    error = await error_of(env, "jira.transitions", {"key": "DEMO-101"})
    assert (error.code, error.message) == ("failed", "Jira: HTTP 503")


async def test_auth_error_is_failed_with_hint(respx_mock: respx.MockRouter, build: Build) -> None:
    respx_mock.get(SITE + TRANSITIONS).mock(return_value=httpx.Response(401, text="SEKRET"))
    env = await build()
    error = await error_of(env, "jira.transitions", {"key": "DEMO-101"})
    assert error.code == "failed"
    assert error.message.startswith("Jira: HTTP 401")
    assert "SEKRET" not in error.message


async def test_transitions_of_odd_shape_is_failed(
    respx_mock: respx.MockRouter, build: Build
) -> None:
    body = {"transitions": [{"id": "31", "name": "X"}]}  # no `to`
    respx_mock.get(SITE + TRANSITIONS).mock(return_value=httpx.Response(200, json=body))
    env = await build()
    error = await error_of(env, "jira.transitions", {"key": "DEMO-101"})
    assert error.code == "failed"
    assert "nieoczekiwany kształt" in error.message


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_branch_key_resolves_from_dev_repo(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    route = respx_mock.get(SITE + TRANSITIONS).mock(return_value=httpx.Response(200, json=TWO))
    env = await build(dev_repo=make_repo(tmp_path, "DEMO-101-opis"))
    result = await invoke(env, "jira.transitions", {"key": "@branch"})
    assert result["key"] == "DEMO-101"
    assert route.call_count == 1


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_branch_key_without_ticket_in_branch(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    env = await build(dev_repo=make_repo(tmp_path, "main"))
    assert (await error_of(env, "jira.transitions", {"key": "@branch"})).code == (
        "no_ticket_in_branch"
    )
    assert len(respx_mock.calls) == 0


async def test_branch_key_without_dev_repo_is_unavailable(build: Build) -> None:
    env = await build(dev_repo=None)
    assert (await error_of(env, "jira.transitions", {"key": "@branch"})).code == "unavailable"


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_transition_accepts_branch_placeholder(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    """`@branch` in `jira.transition` works as in `jira.transitions`, returns the resolved key."""
    respx_mock.get(SITE + TRANSITIONS).mock(return_value=httpx.Response(200, json=TWO))
    post = respx_mock.post(SITE + TRANSITIONS).mock(return_value=httpx.Response(204))
    env = await build(dev_repo=make_repo(tmp_path, "DEMO-101-opis"))
    result = await invoke(env, "jira.transition", {"key": "@branch", "transition_id": "31"})
    assert result == {"key": "DEMO-101", "status": "To Test"}
    assert post.call_count == 1


# jira.transition


async def test_transition_posts_and_refreshes(respx_mock: respx.MockRouter, build: Build) -> None:
    respx_mock.get(SITE + TRANSITIONS).mock(return_value=httpx.Response(200, json=TWO))
    post = respx_mock.post(SITE + TRANSITIONS).mock(return_value=httpx.Response(204))
    env = await build()
    env.clock.advance(10)  # outside the 5 s window from start
    result = await invoke(env, "jira.transition", {"key": "DEMO-101", "transition_id": "31"})
    assert result == {"key": "DEMO-101", "status": "To Test"}
    assert json.loads(post.calls.last.request.content) == {"transition": {"id": "31"}}
    await wait_until(lambda: env.source.calls == 2)  # jira topic refresh


@pytest.mark.parametrize("transition_id", ["99", "41"])
async def test_transition_outside_list_is_not_found_without_post(
    respx_mock: respx.MockRouter, build: Build, transition_id: str
) -> None:
    respx_mock.get(SITE + TRANSITIONS).mock(return_value=httpx.Response(200, json=TWO))
    post = respx_mock.post(SITE + TRANSITIONS).mock(return_value=httpx.Response(204))
    env = await build(transitions_allowed=["Do testów"])  # 41 is filtered out
    error = await error_of(
        env, "jira.transition", {"key": "DEMO-101", "transition_id": transition_id}
    )
    assert error.code == "not_found"
    assert error.message == f"Jira: przejście {transition_id} nie jest dostępne dla DEMO-101"
    assert post.call_count == 0
    assert env.source.calls == 1


async def test_failed_post_does_not_refresh(respx_mock: respx.MockRouter, build: Build) -> None:
    respx_mock.get(SITE + TRANSITIONS).mock(return_value=httpx.Response(200, json=TWO))
    respx_mock.post(SITE + TRANSITIONS).mock(return_value=httpx.Response(400, text="SEKRET"))
    env = await build()
    error = await error_of(env, "jira.transition", {"key": "DEMO-101", "transition_id": "31"})
    assert (error.code, error.message) == ("failed", "Jira: HTTP 400")
    assert env.source.calls == 1


async def test_post_404_is_not_found(respx_mock: respx.MockRouter, build: Build) -> None:
    respx_mock.get(SITE + TRANSITIONS).mock(return_value=httpx.Response(200, json=TWO))
    respx_mock.post(SITE + TRANSITIONS).mock(return_value=httpx.Response(404))
    env = await build()
    error = await error_of(env, "jira.transition", {"key": "DEMO-101", "transition_id": "31"})
    assert error.code == "not_found"


# branch.open_ticket


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_ticket_from_branch(build: Build, tmp_path: Path) -> None:
    env = await build(dev_repo=make_repo(tmp_path, "DEMO-101-opis"))
    assert await invoke(env, "branch.open_ticket", {}) == {"key": "DEMO-101"}
    assert env.opener.urls == [f"{SITE}/browse/DEMO-101"]


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_ticket_on_branch_without_key(build: Build, tmp_path: Path) -> None:
    env = await build(dev_repo=make_repo(tmp_path, "main"))
    assert (await error_of(env, "branch.open_ticket", {})).code == "no_ticket_in_branch"
    assert env.opener.urls == []


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_ticket_uses_custom_regex(build: Build, tmp_path: Path) -> None:
    env = await build(
        dev_repo=make_repo(tmp_path, "feature/DEMO-7-x"),
        branch=BranchConfig(ticket_regex=r"^feature/([A-Z]+-\d+)"),
    )
    assert await invoke(env, "branch.open_ticket", {}) == {"key": "DEMO-7"}


async def test_open_ticket_without_dev_repo_is_unavailable(build: Build) -> None:
    env = await build(dev_repo=None)
    assert (await error_of(env, "branch.open_ticket", {})).code == "unavailable"


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_open_ticket_launch_error_is_failed(build: Build, tmp_path: Path) -> None:
    env = await build(dev_repo=make_repo(tmp_path, "DEMO-101-opis"))
    env.opener.error = LaunchError("Chrome nie wystartował")
    assert (await error_of(env, "branch.open_ticket", {})).code == "failed"


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_locked_session_rejects_before_anything(
    respx_mock: respx.MockRouter, build: Build, tmp_path: Path
) -> None:
    env = await build(dev_repo=make_repo(tmp_path, "DEMO-101-opis"))
    with pytest.raises(ActionError) as excinfo:
        await env.registry.invoke("branch.open_ticket", {}, active=False)
    assert excinfo.value.code == "locked"
    assert env.opener.urls == []


# through ClientHub / HTTP

AUTH = {"Authorization": f"Bearer {'t' * 40}"}
AiohttpClient = Callable[[Any], Awaitable[TestClient[Any, Any]]]


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_http_branch_without_key_is_404_no_ticket(
    aiohttp_client: AiohttpClient, build: Build, tmp_path: Path
) -> None:
    env = await build(dev_repo=make_repo(tmp_path, "main"))
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    store.register("session")
    store.publish("session", SessionData(state=SessionStateName.ACTIVE, since=clock.now()))
    hub = ClientHub(
        store,
        EventBus(clock),
        PrivacyGate(show_counts=True, policy=full_catalog().privacy()),
        env.registry,
        version="t",
    )
    client = await aiohttp_client(build_app(hub, "t" * 40))
    response = await client.post("/api/v1/actions/branch.open_ticket", headers=AUTH)
    assert response.status == 404
    assert (await response.json())["error"]["code"] == "no_ticket_in_branch"
    assert env.opener.urls == []
