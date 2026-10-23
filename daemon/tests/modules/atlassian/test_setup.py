"""The Atlassian wizard: Jira site and token (gateway or site detected), statuses, Bitbucket
workspace and token, repos, save."""

import base64
from collections.abc import Mapping
from typing import Any, cast

import httpx
import pytest
import respx

from tests.helpers.clock import FakeClock
from tests.helpers.platform import fake_platform
from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.i18n import Message
from zerknij.core.setup import CheckStep, ChooseStep, FormStep, Option, SaveStep, SetupContext
from zerknij.core.store import StateStore
from zerknij.modules.atlassian import MODULE
from zerknij.modules.atlassian.bitbucket import API
from zerknij.modules.atlassian.secrets import AtlassianSecrets
from zerknij.modules.atlassian.setup import (
    GATEWAY,
    SETUP,
    check_bitbucket,
    check_jira,
    repo_options,
    status_options,
)

MARKER = "SEKRET"
TOKEN = f"{MARKER}-typed-token"
EMAIL = "me@example.com"
SITE = "https://demo.atlassian.net"
TENANT = f"{SITE}/_edge/tenant_info"
CLOUD_ID = "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b"
GATEWAY_BASE = f"https://api.atlassian.com/ex/jira/{CLOUD_ID}"
STATUSES = [{"name": "To Do"}, {"name": "In Dev"}, {"name": "Done"}, {"name": "In Dev"}]
WORKSPACE = "demo-ws"
USER = f"{API}/user"
REPOS = f"{API}/repositories/{WORKSPACE}"

TYPED_JIRA = {"jira": {"email": EMAIL, "api_token": TOKEN}}
TYPED_BITBUCKET = {"bitbucket": {"email": EMAIL, "api_token": TOKEN}}


def basic(email: str, token: str) -> str:
    return "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode("ascii")


def saved(**parts: tuple[str, str]) -> AtlassianSecrets:
    return AtlassianSecrets.model_validate(
        {name: {"email": email, "api_token": token} for name, (email, token) in parts.items()}
    )


def context(
    *,
    draft: Mapping[str, Any] | None = None,
    draft_secrets: Mapping[str, Any] | None = None,
    secrets: AtlassianSecrets | None = None,
) -> SetupContext:
    return SetupContext(
        owner="atlassian",
        draft={} if draft is None else draft,
        draft_secrets={} if draft_secrets is None else draft_secrets,
        inputs={},
        secrets=secrets,
        state=None,
        http=httpx.AsyncClient,
        platform=fake_platform(),
        services={},
        store=cast(StateStore, None),
        clock=FakeClock(),
        client_url="http://127.0.0.1:18766",
        language="pl",
    )


def step_line(step: str, ok: bool, code: str, **params: Any) -> Check:
    return Check.from_message(f"atlassian.setup.{step}.title", ok, Message(code, params))


def jira_draft(**extra: Any) -> dict[str, Any]:
    return {"jira": {"site": SITE, **extra}}


def bitbucket_draft(**extra: Any) -> dict[str, Any]:
    return {"bitbucket": {"workspace": WORKSPACE, **extra}}


def tenant(respx_mock: respx.MockRouter) -> respx.Route:
    return respx_mock.get(TENANT).mock(
        return_value=httpx.Response(200, json={"cloudId": CLOUD_ID, "other": MARKER})
    )


def statuses_at(respx_mock: respx.MockRouter, base: str, response: httpx.Response) -> respx.Route:
    return respx_mock.get(f"{base}/rest/api/3/status").mock(return_value=response)


def found_statuses() -> httpx.Response:
    return httpx.Response(200, json=STATUSES)


def denied(status: int = 401) -> httpx.Response:
    return httpx.Response(status, json={"message": MARKER})


# --- the manifest --------------------------------------------------------------------------------


def test_manifest_has_the_wizard() -> None:
    assert MODULE.setup is SETUP
    assert GATEWAY == "https://api.atlassian.com/ex/jira/"
    jira, jira_check, statuses, bitbucket, bitbucket_check, repos, save = SETUP.steps
    assert jira == FormStep(
        "jira", fields=("jira.site",), secret_fields=("jira.email", "jira.api_token")
    )
    assert jira_check == CheckStep("jira_check", check_jira)
    assert isinstance(statuses, ChooseStep)
    assert (statuses.key, statuses.field, statuses.multiple, statuses.search) == (
        "statuses",
        "jira.statuses",
        True,
        False,
    )
    assert statuses.options is status_options and statuses.apply is None
    assert bitbucket == FormStep(
        "bitbucket",
        fields=("bitbucket.workspace",),
        secret_fields=("bitbucket.email", "bitbucket.api_token"),
    )
    assert bitbucket_check == CheckStep("bitbucket_check", check_bitbucket)
    assert isinstance(repos, ChooseStep)
    assert (repos.key, repos.field, repos.multiple, repos.search) == (
        "repos",
        "bitbucket.repos",
        True,
        False,
    )
    assert repos.options is repo_options and repos.apply is None
    assert save == SaveStep("save")


# --- Jira check: which base the token works with --------------------------------------------------


async def test_a_scoped_token_works_through_the_gateway(respx_mock: respx.MockRouter) -> None:
    info = tenant(respx_mock)
    gateway = statuses_at(respx_mock, GATEWAY_BASE, found_statuses())
    site = statuses_at(respx_mock, SITE, found_statuses())
    outcome = await check_jira(context(draft=jira_draft(), draft_secrets=TYPED_JIRA))
    assert outcome.ok is True
    assert dict(outcome.draft) == {"jira.api_base": GATEWAY_BASE}
    assert outcome.lines == (
        step_line("jira_check", True, "atlassian.setup.jira_check.scoped", count=3),
    )
    assert "Authorization" not in info.calls.last.request.headers  # no credentials to the site
    assert gateway.calls.last.request.headers["Authorization"] == basic(EMAIL, TOKEN)
    assert not site.called


@pytest.mark.parametrize("status", [401, 403])
async def test_a_classic_token_falls_back_to_the_site(
    respx_mock: respx.MockRouter, status: int
) -> None:
    tenant(respx_mock)
    statuses_at(respx_mock, GATEWAY_BASE, denied(status))
    site = statuses_at(respx_mock, SITE, found_statuses())
    draft = jira_draft(api_base="https://api.atlassian.com/ex/jira/old")
    outcome = await check_jira(context(draft=draft, draft_secrets=TYPED_JIRA))
    assert outcome.ok is True
    assert dict(outcome.draft) == {"jira.api_base": None}
    assert outcome.lines == (
        step_line("jira_check", True, "atlassian.setup.jira_check.classic", count=3),
    )
    assert site.calls.last.request.headers["Authorization"] == basic(EMAIL, TOKEN)


async def test_a_token_refused_on_both_bases(respx_mock: respx.MockRouter) -> None:
    tenant(respx_mock)
    statuses_at(respx_mock, GATEWAY_BASE, denied(401))
    statuses_at(respx_mock, SITE, denied(403))
    outcome = await check_jira(context(draft=jira_draft(), draft_secrets=TYPED_JIRA))
    assert outcome.ok is False
    assert outcome.draft == {}
    assert outcome.lines == (step_line("jira_check", False, "atlassian.setup.jira_check.refused"),)
    assert MARKER not in repr(outcome)


@pytest.mark.parametrize(
    ("gateway", "message"),
    [
        (httpx.Response(500, text=MARKER), "Jira: HTTP 500"),
        (httpx.Response(404, text=MARKER), "Jira: HTTP 404"),
        (httpx.Response(200, text=f"<p>{MARKER}</p>"), "Jira: odpowiedź nie jest JSON-em"),
    ],
)
async def test_other_gateway_errors_stop_the_check(
    respx_mock: respx.MockRouter, gateway: httpx.Response, message: str
) -> None:
    tenant(respx_mock)
    statuses_at(respx_mock, GATEWAY_BASE, gateway)
    site = statuses_at(respx_mock, SITE, found_statuses())
    outcome = await check_jira(context(draft=jira_draft(), draft_secrets=TYPED_JIRA))
    assert outcome.ok is False
    assert outcome.draft == {}
    assert outcome.lines == (step_line("jira_check", False, "check.message", message=message),)
    assert not site.called
    assert MARKER not in repr(outcome)


async def test_a_site_error_after_the_gateway_refusal(respx_mock: respx.MockRouter) -> None:
    tenant(respx_mock)
    statuses_at(respx_mock, GATEWAY_BASE, denied(401))
    statuses_at(respx_mock, SITE, httpx.Response(502, text=MARKER))
    outcome = await check_jira(context(draft=jira_draft(), draft_secrets=TYPED_JIRA))
    assert outcome.ok is False
    assert outcome.lines == (
        step_line("jira_check", False, "check.message", message="Jira: HTTP 502"),
    )


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404, text=MARKER),
        httpx.Response(200, text=f"<html>{MARKER}</html>"),
        httpx.Response(200, json={"cloud": MARKER}),
        httpx.Response(200, json={"cloudId": f"../{MARKER}"}),
        httpx.Response(200, json={"cloudId": ""}),
        httpx.Response(200, json=[MARKER]),
        httpx.Response(302, headers={"Location": f"https://evil.example/{MARKER}"}),
    ],
)
async def test_no_cloud_id_stops_the_check(
    respx_mock: respx.MockRouter, response: httpx.Response
) -> None:
    respx_mock.get(TENANT).mock(return_value=response)
    gateway = respx_mock.route(host="api.atlassian.com").mock(return_value=found_statuses())
    site = statuses_at(respx_mock, SITE, found_statuses())
    outcome = await check_jira(context(draft=jira_draft(), draft_secrets=TYPED_JIRA))
    assert outcome.ok is False
    assert outcome.draft == {}
    assert outcome.lines == (step_line("jira_check", False, "atlassian.setup.jira_check.no_cloud"),)
    assert not gateway.called and not site.called
    assert MARKER not in repr(outcome)


async def test_tenant_info_connection_error(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(TENANT).mock(side_effect=httpx.ConnectError(MARKER))
    outcome = await check_jira(context(draft=jira_draft(), draft_secrets=TYPED_JIRA))
    assert outcome.ok is False
    assert outcome.lines == (
        step_line(
            "jira_check", False, "check.message", message="Jira: błąd połączenia (ConnectError)"
        ),
    )


async def test_the_saved_credentials_when_none_were_typed(respx_mock: respx.MockRouter) -> None:
    tenant(respx_mock)
    gateway = statuses_at(respx_mock, GATEWAY_BASE, found_statuses())
    secrets = saved(jira=("saved@example.com", "saved-token"))
    outcome = await check_jira(context(draft=jira_draft(), secrets=secrets))
    assert outcome.ok is True
    assert gateway.calls.last.request.headers["Authorization"] == basic(
        "saved@example.com", "saved-token"
    )


async def test_a_typed_token_with_the_saved_email(respx_mock: respx.MockRouter) -> None:
    tenant(respx_mock)
    gateway = statuses_at(respx_mock, GATEWAY_BASE, found_statuses())
    secrets = saved(jira=("saved@example.com", "saved-token"))
    typed = {"jira": {"api_token": TOKEN}}
    await check_jira(context(draft=jira_draft(), draft_secrets=typed, secrets=secrets))
    assert gateway.calls.last.request.headers["Authorization"] == basic("saved@example.com", TOKEN)


@pytest.mark.parametrize(
    ("typed", "secrets"),
    [
        ({}, None),
        ({}, AtlassianSecrets()),
        ({"jira": {"email": EMAIL}}, None),
        ({"jira": {"api_token": TOKEN}}, saved(bitbucket=(EMAIL, "bitbucket-token"))),
    ],
)
async def test_missing_credentials_make_no_request(
    respx_mock: respx.MockRouter, typed: dict[str, Any], secrets: AtlassianSecrets | None
) -> None:
    info = tenant(respx_mock)
    outcome = await check_jira(context(draft=jira_draft(), draft_secrets=typed, secrets=secrets))
    assert outcome.ok is False
    assert outcome.lines == (step_line("jira_check", False, "atlassian.setup.no_credentials"),)
    assert not info.called


async def test_invalid_credentials_make_no_request(respx_mock: respx.MockRouter) -> None:
    info = tenant(respx_mock)
    typed = {"jira": {"email": EMAIL, "api_token": f"{MARKER} with spaces"}}
    outcome = await check_jira(context(draft=jira_draft(), draft_secrets=typed))
    assert outcome.ok is False
    assert outcome.lines == (step_line("jira_check", False, "atlassian.setup.no_credentials"),)
    assert not info.called
    assert MARKER not in repr(outcome)


@pytest.mark.parametrize(
    "draft",
    [
        {},
        {"jira": None},
        {"jira": {}},
        {"jira": {"site": "http://demo.atlassian.net"}},
        {"jira": {"site": "https://demo.atlassian.net/?x=1"}},
        {"jira": {"site": "https://user:pass@demo.atlassian.net"}},
        {"jira": {"site": 7}},
    ],
)
async def test_a_missing_or_invalid_site_makes_no_request(
    respx_mock: respx.MockRouter, draft: dict[str, Any]
) -> None:
    route = respx_mock.route().mock(return_value=found_statuses())
    outcome = await check_jira(context(draft=draft, draft_secrets=TYPED_JIRA))
    assert outcome.ok is False
    assert outcome.lines == (step_line("jira_check", False, "atlassian.setup.jira_check.no_site"),)
    assert not route.called


async def test_a_site_with_a_trailing_slash(respx_mock: respx.MockRouter) -> None:
    tenant(respx_mock)
    statuses_at(respx_mock, GATEWAY_BASE, found_statuses())
    draft = {"jira": {"site": f"{SITE}/"}}
    outcome = await check_jira(context(draft=draft, draft_secrets=TYPED_JIRA))
    assert outcome.ok is True


# --- Jira statuses ---------------------------------------------------------------------------------


async def test_statuses_through_the_drafted_base_with_saved_ones_preselected(
    respx_mock: respx.MockRouter,
) -> None:
    gateway = statuses_at(respx_mock, GATEWAY_BASE, found_statuses())
    draft = jira_draft(api_base=GATEWAY_BASE, statuses=["In Dev", "Gone"])
    options = await status_options(context(draft=draft, draft_secrets=TYPED_JIRA))
    assert options == (
        Option("To Do", "To Do"),
        Option("In Dev", "In Dev", selected=True),
        Option("Done", "Done"),
    )
    assert gateway.calls.last.request.headers["Authorization"] == basic(EMAIL, TOKEN)


async def test_statuses_through_the_site_without_an_api_base(
    respx_mock: respx.MockRouter,
) -> None:
    site = statuses_at(respx_mock, SITE, found_statuses())
    secrets = saved(jira=("saved@example.com", "saved-token"))
    options = await status_options(context(draft=jira_draft(), secrets=secrets))
    assert [option.value for option in options] == ["To Do", "In Dev", "Done"]
    assert not any(option.selected for option in options)
    assert site.calls.last.request.headers["Authorization"] == basic(
        "saved@example.com", "saved-token"
    )


async def test_status_errors_carry_constant_messages(respx_mock: respx.MockRouter) -> None:
    statuses_at(respx_mock, SITE, denied(401))
    with pytest.raises(SourceFailure) as info:
        await status_options(context(draft=jira_draft(), draft_secrets=TYPED_JIRA))
    assert info.value.message.startswith("Jira: HTTP 401")
    assert MARKER not in info.value.message


async def test_statuses_without_credentials_or_site_list_nothing(
    respx_mock: respx.MockRouter,
) -> None:
    route = respx_mock.route().mock(return_value=found_statuses())
    assert await status_options(context(draft=jira_draft())) == ()
    assert await status_options(context(draft={}, draft_secrets=TYPED_JIRA)) == ()
    assert not route.called


# --- Bitbucket -----------------------------------------------------------------------------------


def repos_page(*slugs: str) -> httpx.Response:
    return httpx.Response(200, json={"values": [{"slug": slug} for slug in slugs]})


async def test_bitbucket_check_counts_the_repos(respx_mock: respx.MockRouter) -> None:
    user = respx_mock.get(USER).mock(return_value=httpx.Response(200, json={"uuid": "{u-1}"}))
    repos = respx_mock.get(REPOS).mock(return_value=repos_page("beta", "alpha"))
    outcome = await check_bitbucket(context(draft=bitbucket_draft(), draft_secrets=TYPED_BITBUCKET))
    assert outcome.ok is True
    assert outcome.draft == {}
    assert outcome.lines == (
        step_line("bitbucket_check", True, "atlassian.setup.bitbucket_check.ok", count=2),
    )
    assert user.calls.last.request.headers["Authorization"] == basic(EMAIL, TOKEN)
    assert repos.calls.last.request.headers["Authorization"] == basic(EMAIL, TOKEN)


async def test_bitbucket_check_with_the_saved_credentials(respx_mock: respx.MockRouter) -> None:
    user = respx_mock.get(USER).mock(return_value=httpx.Response(200, json={"uuid": "{u-1}"}))
    respx_mock.get(REPOS).mock(return_value=repos_page("alpha"))
    secrets = saved(bitbucket=("saved@example.com", "saved-token"))
    outcome = await check_bitbucket(context(draft=bitbucket_draft(), secrets=secrets))
    assert outcome.ok is True
    assert user.calls.last.request.headers["Authorization"] == basic(
        "saved@example.com", "saved-token"
    )


async def test_bitbucket_check_without_repos(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(USER).mock(return_value=httpx.Response(200, json={"uuid": "{u-1}"}))
    respx_mock.get(REPOS).mock(return_value=repos_page())
    outcome = await check_bitbucket(context(draft=bitbucket_draft(), draft_secrets=TYPED_BITBUCKET))
    assert outcome.ok is False
    assert outcome.lines == (
        step_line("bitbucket_check", False, "atlassian.setup.bitbucket_check.no_repos"),
    )


@pytest.mark.parametrize(
    ("user", "repos", "message"),
    [
        (
            denied(401),
            repos_page("alpha"),
            "Bitbucket: HTTP 401, sprawdź atlassian.bitbucket w secrets.yaml"
            " (token API z zakresami Bitbucketa)",
        ),
        (httpx.Response(200, json={"uuid": "{u-1}"}), denied(404), "Bitbucket demo-ws: HTTP 404"),
        (httpx.Response(200, json={"uuid": "{u-1}"}), denied(500), "Bitbucket demo-ws: HTTP 500"),
        (httpx.Response(200, json={"name": MARKER}), repos_page("alpha"), None),
    ],
)
async def test_bitbucket_errors_are_constant(
    respx_mock: respx.MockRouter,
    user: httpx.Response,
    repos: httpx.Response,
    message: str | None,
) -> None:
    respx_mock.get(USER).mock(return_value=user)
    respx_mock.get(REPOS).mock(return_value=repos)
    outcome = await check_bitbucket(context(draft=bitbucket_draft(), draft_secrets=TYPED_BITBUCKET))
    assert outcome.ok is False
    (line,) = outcome.lines
    assert line.code == "check.message"
    if message is not None:
        assert line == step_line("bitbucket_check", False, "check.message", message=message)
    assert MARKER not in repr(outcome)


@pytest.mark.parametrize(
    "draft",
    [{}, {"bitbucket": None}, {"bitbucket": {}}, {"bitbucket": {"workspace": "a/b"}}],
)
async def test_bitbucket_without_a_valid_workspace_makes_no_request(
    respx_mock: respx.MockRouter, draft: dict[str, Any]
) -> None:
    route = respx_mock.route().mock(return_value=repos_page("alpha"))
    outcome = await check_bitbucket(context(draft=draft, draft_secrets=TYPED_BITBUCKET))
    assert outcome.ok is False
    assert outcome.lines == (
        step_line("bitbucket_check", False, "atlassian.setup.bitbucket_check.no_workspace"),
    )
    assert not route.called


async def test_bitbucket_without_credentials_makes_no_request(
    respx_mock: respx.MockRouter,
) -> None:
    route = respx_mock.route().mock(return_value=repos_page("alpha"))
    secrets = saved(jira=(EMAIL, "jira-token"))
    outcome = await check_bitbucket(context(draft=bitbucket_draft(), secrets=secrets))
    assert outcome.lines == (step_line("bitbucket_check", False, "atlassian.setup.no_credentials"),)
    assert not route.called


async def test_repos_sorted_with_saved_ones_preselected(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(REPOS).mock(return_value=repos_page("gamma", "Alpha", "beta"))
    draft = bitbucket_draft(repos=["beta", "gone"])
    options = await repo_options(context(draft=draft, draft_secrets=TYPED_BITBUCKET))
    assert options == (
        Option("Alpha", "Alpha"),
        Option("beta", "beta", selected=True),
        Option("gamma", "gamma"),
    )


async def test_repo_errors_carry_constant_messages(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(REPOS).mock(return_value=denied(403))
    with pytest.raises(SourceFailure) as info:
        await repo_options(context(draft=bitbucket_draft(), draft_secrets=TYPED_BITBUCKET))
    assert info.value.message.startswith("Bitbucket demo-ws: HTTP 403")
    assert MARKER not in info.value.message


async def test_repos_without_credentials_or_workspace_list_nothing(
    respx_mock: respx.MockRouter,
) -> None:
    route = respx_mock.route().mock(return_value=repos_page("alpha"))
    assert await repo_options(context(draft=bitbucket_draft())) == ()
    assert await repo_options(context(draft={}, draft_secrets=TYPED_BITBUCKET)) == ()
    assert not route.called
