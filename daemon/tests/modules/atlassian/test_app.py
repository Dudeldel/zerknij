"""The whole daemon with Jira and Bitbucket: privacy while locked (spec §6, §7.4, §7.5, §9)."""

import json
from pathlib import Path
from typing import Any

import aiohttp
import httpx
import pytest
import respx

from tests.helpers.bitbucket_fixtures import (
    CREDENTIALS as BITBUCKET_CREDENTIALS,
)
from tests.helpers.bitbucket_fixtures import (
    WORKSPACE,
    bitbucket_config,
    pr_page,
    pull_request,
    user_body,
)
from tests.helpers.config import make_secrets
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.jira_fixtures import (
    ALL_STATUSES,
    SITE,
    issue,
    jira_config,
    search_page,
    status_list,
)
from tests.helpers.jira_fixtures import CREDENTIALS as JIRA_CREDENTIALS
from tests.helpers.opener import RecordingOpener
from tests.helpers.wait import wait_until
from tests.test_app import AUTH, RecordingFactory, make_daemon, status
from zerknij import app
from zerknij.core.topics import TopicStatus
from zerknij.modules import browser as browser_module

pytestmark = pytest.mark.linux_only

BITBUCKET_API = "https://api.bitbucket.org/2.0"
LEAK_MARKER = "SEKRET"
JIRA_KEYS = ["DEMO-101", "DEMO-102", "DEMO-103"]
# Bitbucket: two PRs in `alpha`, one in `beta`.
ALPHA_PR_NUMBERS = [1, 2]
BETA_PR_NUMBERS = [3]
PR_COUNT = len(ALPHA_PR_NUMBERS) + len(BETA_PR_NUMBERS)


def mock_services(respx_mock: respx.MockRouter) -> None:
    """Jira and Bitbucket with content whose leak would be immediately visible (`SEKRET`)."""
    respx_mock.get(f"{SITE}/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=status_list(ALL_STATUSES))
    )
    tickets = [issue(key, summary=f"{LEAK_MARKER} ticket {key}") for key in JIRA_KEYS]
    respx_mock.post(f"{SITE}/rest/api/3/search/jql").mock(
        return_value=httpx.Response(200, json=search_page(tickets))
    )
    respx_mock.get(f"{BITBUCKET_API}/user").mock(return_value=httpx.Response(200, json=user_body()))
    for repo, numbers in (("alpha", ALPHA_PR_NUMBERS), ("beta", BETA_PR_NUMBERS)):
        values = [pull_request(n, title=f"{LEAK_MARKER} PR {n}") for n in numbers]
        respx_mock.get(f"{BITBUCKET_API}/repositories/{WORKSPACE}/{repo}/pullrequests").mock(
            return_value=httpx.Response(200, json=pr_page(values))
        )


def topic_ok(daemon: app.Daemon, name: str) -> bool:
    return status(daemon, name) == TopicStatus.OK


async def receive_text_until(ws: aiohttp.ClientWebSocketResponse, session_state: str) -> str:
    """Raw text of the first snapshot with the given session state."""
    while True:
        text = await ws.receive_str(timeout=3)
        message = json.loads(text)
        if message["type"] != "snapshot":
            continue
        data = message["topics"]["session"]["data"]
        if data is not None and data["state"] == session_state:
            return text


async def post_action(
    http: aiohttp.ClientSession, port: int, name: str, params: dict[str, Any]
) -> tuple[int, dict[str, Any]]:
    async with http.post(f"http://127.0.0.1:{port}/api/v1/actions/{name}", json=params) as resp:
        return resp.status, await resp.json()


async def test_daemon_with_jira_and_bitbucket_hides_content_when_locked(
    private_bus: str,
    tmp_path: Path,
    respx_mock: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = RecordingOpener()
    # Actions get the opener at registration, so the swap must precede creating the Daemon.
    monkeypatch.setattr(browser_module, "ChromeOpener", lambda *_args, **_kwargs: opener)
    mock_services(respx_mock)
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    factory = RecordingFactory()
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        jira=jira_config(),
        bitbucket=bitbucket_config(),
        secrets=make_secrets(jira=JIRA_CREDENTIALS, bitbucket=BITBUCKET_CREDENTIALS),
        http_factory=factory,
    )
    assert len(factory.clients) == 4  # Jira, Bitbucket, Claude limits and cover art, no weather
    assert not any(client.is_closed for client in factory.clients)
    expected_actions = {
        "jira.open",
        "jira.transitions",
        "jira.transition",
        "branch.open_ticket",
        "bitbucket.open",
        "branch.open_pr",
        "source.refresh",
    }
    assert expected_actions <= set(daemon.registry.names())
    await daemon.start()
    stopped = False
    try:
        await wait_until(lambda: topic_ok(daemon, "jira") and topic_ok(daemon, "bitbucket"), 3)
        port = daemon.server.bound_port
        url = f"http://127.0.0.1:{port}/api/v1/ws"
        async with aiohttp.ClientSession(headers=AUTH) as http, http.ws_connect(url) as ws:
            active_text = await receive_text_until(ws, "active")
            active = json.loads(active_text)
            assert set(active["topics"]["health"]["data"]["sources"]) >= {"jira", "bitbucket"}
            assert len(active["topics"]["jira"]["data"]["issues"]) == len(JIRA_KEYS)
            assert LEAK_MARKER in active_text  # test control: the content is visible in `active`

            desktop.session.set_locked(True)
            locked_text = await receive_text_until(ws, "locked")
            locked = json.loads(locked_text)["topics"]
            assert locked["jira"]["status"] == "redacted"
            assert locked["jira"]["data"] == {"count": len(JIRA_KEYS)}
            assert locked["bitbucket"]["status"] == "redacted"
            assert locked["bitbucket"]["data"] == {"count": PR_COUNT}
            for forbidden in (LEAK_MARKER, "summary", "title", "url", *JIRA_KEYS, "alpha#"):
                assert forbidden not in locked_text

            status_code, body = await post_action(http, port, "jira.open", {"key": JIRA_KEYS[0]})
            assert status_code == 423
            assert body["error"]["code"] == "locked"
            assert opener.urls == []

            desktop.session.set_locked(False)
            await receive_text_until(ws, "active")
            await wait_until(daemon.hub.active, 3)
            bitbucket = daemon.store.get("bitbucket")
            assert bitbucket is not None and bitbucket.data is not None
            review = bitbucket.data["reviews"][0]
            status_code, body = await post_action(
                http, port, "bitbucket.open", {"id": review["id"]}
            )
            assert status_code == 200, body
            assert opener.urls == [review["url"]]
            assert review["url"].startswith(f"https://bitbucket.org/{WORKSPACE}/")
        await daemon.stop()
        stopped = True
    finally:
        if not stopped:
            await daemon.stop()
        desktop.bus.disconnect()
    assert len(factory.clients) == 4
    assert all(client.is_closed for client in factory.clients)
