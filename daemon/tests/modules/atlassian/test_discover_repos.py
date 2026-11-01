"""`doctor --discover-repos`: client methods, `check_repo_discovery`, `run_checks`, CLI flag."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx

from tests.helpers.bitbucket_fixtures import (
    CREDENTIALS,
    MY_UUID,
    WORKSPACE,
    bitbucket_config,
    pr_page,
    pull_request,
    repo_page,
    user_body,
)
from tests.helpers.checks import stub_check
from tests.helpers.doctor_lines import line, names
from tests.helpers.platform import fake_platform, windows_session_unreadable
from zerknij import cli, doctor
from zerknij.cli import build_parser, main
from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.doctor import run_checks
from zerknij.modules.atlassian.bitbucket import API, BitbucketClient
from zerknij.modules.atlassian.checks import check_repo_discovery
from zerknij.modules.atlassian.config import AtlassianSection
from zerknij.modules.atlassian.secrets import AtlassianSecrets
from zerknij.platform import private_files

REPOS = f"{API}/repositories/{WORKSPACE}"
SECRETS = AtlassianSecrets(bitbucket=CREDENTIALS)
NOW = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
NAME = "Bitbucket: repo z review (30 dni)"
HIT = httpx.Response(200, json=pr_page([pull_request(1)]))
MISS = httpx.Response(200, json=pr_page([]))


def pulls(repo: str) -> str:
    return f"{REPOS}/{repo}/pullrequests"


@pytest.fixture
async def client() -> BitbucketClient:
    return BitbucketClient(httpx.AsyncClient(), credentials=CREDENTIALS)


# open_prs_for_branch


async def test_open_prs_for_branch_returns_numbers_in_order(
    respx_mock: respx.MockRouter, client: BitbucketClient
) -> None:
    body = pr_page([pull_request(9), pull_request(3)])
    route = respx_mock.get(pulls("alpha")).mock(return_value=httpx.Response(200, json=body))
    assert await client.open_prs_for_branch(WORKSPACE, "alpha", "feature/x") == [9, 3]
    assert route.calls.last.request.url.params["q"] == (
        'source.branch.name="feature/x" AND state="OPEN"'
    )


async def test_open_prs_for_branch_failure_names_repo_only(
    respx_mock: respx.MockRouter, client: BitbucketClient
) -> None:
    respx_mock.get(pulls("alpha")).mock(return_value=httpx.Response(503, text="SEKRET"))
    with pytest.raises(SourceFailure) as excinfo:
        await client.open_prs_for_branch(WORKSPACE, "alpha", "x")
    assert excinfo.value.message == "Bitbucket demo-ws/alpha: HTTP 503"


@pytest.mark.parametrize(
    "body", [{"values": "x"}, {"values": [{"title": "t"}]}, {}, {"values": [{"id": "7"}]}]
)
async def test_open_prs_for_branch_odd_shape_is_internal(
    respx_mock: respx.MockRouter, client: BitbucketClient, body: dict[str, object]
) -> None:
    respx_mock.get(pulls("alpha")).mock(return_value=httpx.Response(200, json=body))
    with pytest.raises(SourceFailure) as excinfo:
        await client.open_prs_for_branch(WORKSPACE, "alpha", "x")
    assert "nieoczekiwany kształt" in excinfo.value.message


# workspace_repos


async def test_workspace_repos_follows_next(
    respx_mock: respx.MockRouter, client: BitbucketClient
) -> None:
    second = f"{REPOS}?page=2"
    first_route = respx_mock.get(REPOS, params={"pagelen": "100"}).mock(
        return_value=httpx.Response(200, json=repo_page(["alpha", "beta"], second))
    )
    second_route = respx_mock.get(REPOS, params={"page": "2"}).mock(
        return_value=httpx.Response(200, json=repo_page(["gamma"]))
    )
    assert await client.workspace_repos(WORKSPACE) == ["alpha", "beta", "gamma"]
    params = first_route.calls.last.request.url.params
    assert params["fields"] == "values.slug,next"
    assert params["pagelen"] == "100"
    assert second_route.call_count == 1


async def test_workspace_repos_rejects_foreign_next(
    respx_mock: respx.MockRouter, client: BitbucketClient
) -> None:
    body = repo_page(["alpha"], "https://evil.invalid/2.0/repositories/demo-ws?page=2")
    respx_mock.get(REPOS).mock(return_value=httpx.Response(200, json=body))
    with pytest.raises(SourceFailure) as excinfo:
        await client.workspace_repos(WORKSPACE)
    assert excinfo.value.kind == "internal"


async def test_workspace_repos_stops_after_50_pages(
    respx_mock: respx.MockRouter, client: BitbucketClient
) -> None:
    route = respx_mock.get(REPOS).mock(
        return_value=httpx.Response(200, json=repo_page(["a"], f"{REPOS}?page=2"))
    )
    assert len(await client.workspace_repos(WORKSPACE)) == 50
    assert route.call_count == 50


# reviewed_since


async def test_reviewed_since_sends_query_and_states(
    respx_mock: respx.MockRouter, client: BitbucketClient
) -> None:
    route = respx_mock.get(pulls("alpha")).mock(return_value=HIT)
    since = datetime(2026, 9, 1, 10, 0, tzinfo=UTC)
    assert await client.reviewed_since(WORKSPACE, "alpha", MY_UUID, since) is True
    params = route.calls.last.request.url.params
    assert params["q"] == (
        'reviewers.uuid="{11111111-1111-1111-1111-111111111111}"'
        " AND updated_on > 2026-09-01T10:00:00+00:00"
    )
    assert params.get_list("state") == ["OPEN", "MERGED", "DECLINED"]
    assert params["pagelen"] == "1"


async def test_reviewed_since_empty_values_is_false(
    respx_mock: respx.MockRouter, client: BitbucketClient
) -> None:
    respx_mock.get(pulls("alpha")).mock(return_value=MISS)
    assert await client.reviewed_since(WORKSPACE, "alpha", MY_UUID, NOW) is False


async def test_reviewed_since_converts_to_utc(
    respx_mock: respx.MockRouter, client: BitbucketClient
) -> None:
    from datetime import timedelta, timezone

    route = respx_mock.get(pulls("alpha")).mock(return_value=MISS)
    since = datetime(2026, 9, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))
    await client.reviewed_since(WORKSPACE, "alpha", MY_UUID, since)
    assert route.calls.last.request.url.params["q"].endswith(
        "updated_on > 2026-09-01T10:00:00+00:00"
    )


async def test_reviewed_since_odd_shape_is_internal(
    respx_mock: respx.MockRouter, client: BitbucketClient
) -> None:
    respx_mock.get(pulls("alpha")).mock(return_value=httpx.Response(200, json={"values": 5}))
    with pytest.raises(SourceFailure) as excinfo:
        await client.reviewed_since(WORKSPACE, "alpha", MY_UUID, NOW)
    assert "nieoczekiwany kształt" in excinfo.value.message


# check_repo_discovery


def mock_workspace(respx_mock: respx.MockRouter, slugs: list[str]) -> None:
    respx_mock.get(f"{API}/user").mock(return_value=httpx.Response(200, json=user_body()))
    respx_mock.get(REPOS).mock(return_value=httpx.Response(200, json=repo_page(slugs)))


async def test_discovery_without_section() -> None:
    assert (
        line(await check_repo_discovery(AtlassianSection(), SECRETS, now=NOW))
        == f"✘ {NAME}: pominięto: brak sekcji atlassian.bitbucket w config.yaml"
    )


async def test_discovery_without_credentials() -> None:
    config = AtlassianSection(bitbucket=bitbucket_config())
    expected = f"✘ {NAME}: pominięto: brak poświadczeń z secrets.yaml"
    assert line(await check_repo_discovery(config, None, now=NOW)) == expected
    assert line(await check_repo_discovery(config, AtlassianSecrets(), now=NOW)) == expected


async def test_discovery_reports_repo_missing_from_config(respx_mock: respx.MockRouter) -> None:
    mock_workspace(respx_mock, ["alpha", "beta", "gamma"])
    alpha = respx_mock.get(pulls("alpha")).mock(return_value=HIT)
    respx_mock.get(pulls("beta")).mock(return_value=MISS)
    respx_mock.get(pulls("gamma")).mock(return_value=HIT)
    check = await check_repo_discovery(
        AtlassianSection(bitbucket=bitbucket_config()), SECRETS, now=NOW
    )
    assert (
        line(check)
        == f"✘ {NAME}: repo z review: alpha, gamma; brak w atlassian.bitbucket.repos: gamma"
    )
    params = alpha.calls.last.request.url.params
    assert params["q"].endswith("updated_on > 2026-09-01T12:00:00+00:00")
    assert params["q"].startswith('reviewers.uuid="{11111111-1111-1111-1111-111111111111}"')


async def test_discovery_all_hits_configured(respx_mock: respx.MockRouter) -> None:
    mock_workspace(respx_mock, ["beta", "alpha", "gamma"])
    respx_mock.get(pulls("alpha")).mock(return_value=HIT)
    respx_mock.get(pulls("beta")).mock(return_value=HIT)
    respx_mock.get(pulls("gamma")).mock(return_value=MISS)
    check = await check_repo_discovery(
        AtlassianSection(bitbucket=bitbucket_config()), SECRETS, now=NOW
    )
    assert (
        line(check)
        == f"✔ {NAME}: repo z review: alpha, beta; wszystkie w atlassian.bitbucket.repos"
    )


async def test_discovery_no_hits(respx_mock: respx.MockRouter) -> None:
    mock_workspace(respx_mock, ["alpha", "beta"])
    respx_mock.get(pulls("alpha")).mock(return_value=MISS)
    respx_mock.get(pulls("beta")).mock(return_value=MISS)
    check = await check_repo_discovery(
        AtlassianSection(bitbucket=bitbucket_config()), SECRETS, now=NOW
    )
    assert line(check) == f"✔ {NAME}: brak repo z review w 30 dniach"


async def test_discovery_error_has_no_partial_list(respx_mock: respx.MockRouter) -> None:
    mock_workspace(respx_mock, ["alpha", "beta"])
    respx_mock.get(pulls("alpha")).mock(return_value=HIT)
    respx_mock.get(pulls("beta")).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "5"}, text="SEKRET")
    )
    check = await check_repo_discovery(
        AtlassianSection(bitbucket=bitbucket_config()), SECRETS, now=NOW
    )
    assert not check.ok
    assert line(check).startswith(f"✘ {NAME}: ")
    assert "429" in line(check)
    assert "alpha" not in line(check)
    assert "SEKRET" not in line(check)


async def test_discovery_workspace_failure(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API}/user").mock(return_value=httpx.Response(401, text="SEKRET"))
    check = await check_repo_discovery(
        AtlassianSection(bitbucket=bitbucket_config()), SECRETS, now=NOW
    )
    assert line(check).startswith(f"✘ {NAME}: Bitbucket: HTTP 401")
    assert "SEKRET" not in line(check)


async def test_discovery_runs_at_most_four_requests_at_once(
    respx_mock: respx.MockRouter,
) -> None:
    import asyncio

    slugs = [f"r{n}" for n in range(10)]
    mock_workspace(respx_mock, slugs)
    running = peak = 0

    async def slow(_request: httpx.Request) -> httpx.Response:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.02)
        running -= 1
        return MISS

    respx_mock.get(url__regex=rf"{REPOS}/r\d+/pullrequests").mock(side_effect=slow)
    check = await check_repo_discovery(
        AtlassianSection(bitbucket=bitbucket_config()), SECRETS, now=NOW
    )
    assert check.ok
    assert peak == 4


async def test_discovery_uses_current_time_by_default(respx_mock: respx.MockRouter) -> None:
    mock_workspace(respx_mock, ["alpha"])
    route = respx_mock.get(pulls("alpha")).mock(return_value=MISS)
    await check_repo_discovery(AtlassianSection(bitbucket=bitbucket_config()), SECRETS)
    assert "updated_on > 20" in route.calls.last.request.url.params["q"]


# run_checks and CLI


def setup_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.yaml").write_text(
        f"bitbucket:\n  workspace: {WORKSPACE}\n  repos: [alpha, beta]\n", encoding="utf-8"
    )
    secrets_file = config_dir / "secrets.yaml"
    secrets_file.write_text(
        "bitbucket:\n  email: ktos@example.invalid\n  api_token: test-token-bb-123\n",
        encoding="utf-8",
    )
    private_files.restrict(secrets_file)
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", "unix:path=/nonexistent/ds-system")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent/ds-session")


@pytest.mark.parametrize("flag", [False, True])
async def test_run_checks_adds_discovery_at_end_only_on_flag(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, flag: bool
) -> None:
    setup_env(monkeypatch, tmp_path)
    mock_workspace(respx_mock, ["alpha", "beta"])
    respx_mock.get(pulls("alpha")).mock(return_value=MISS)
    respx_mock.get(pulls("beta")).mock(return_value=MISS)
    platform = fake_platform(launcher=object())
    checks = await run_checks(discover_repos=flag, platform=platform)
    found = names(checks)
    assert (NAME in found) is flag
    if flag:
        assert found[-1] == NAME


def test_parser_has_discover_repos_flag() -> None:
    parser = build_parser()
    assert parser.parse_args(["doctor", "--discover-repos"]).discover_repos is True
    assert parser.parse_args(["doctor"]).discover_repos is False


def test_doctor_passes_flag_to_run_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bool] = []

    async def fake_run_checks(*, discover_repos: bool = False) -> list[Check]:
        seen.append(discover_repos)
        return [stub_check("x", True, "ok")]

    monkeypatch.setattr(doctor, "run_checks", fake_run_checks)
    # Real logging setup caches loggers, which would hide them from later `capture_logs`.
    monkeypatch.setattr(cli, "configure_logging", lambda level, *, log_file=None: None)
    assert main(["doctor", "--discover-repos"]) == 0
    assert main(["doctor"]) == 0
    assert seen == [True, False]
    assert cli is not None


async def test_run_checks_with_flag_and_broken_config_skips_discovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))  # without config.yaml
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", "unix:path=/nonexistent/ds-system")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent/ds-session")
    windows_session_unreadable(monkeypatch)
    checks = await run_checks(discover_repos=True)
    assert line(checks[-1]) == f"✘ {NAME}: pominięto: błąd config.yaml"
