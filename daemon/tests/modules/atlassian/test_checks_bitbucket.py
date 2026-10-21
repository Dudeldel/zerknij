"""`doctor`: the Bitbucket check (spec §4.4, §7.5)."""

from pathlib import Path

import httpx
import pytest
import respx

from tests.helpers.bitbucket_fixtures import (
    CREDENTIALS,
    WORKSPACE,
    bitbucket_config,
    pr_page,
    pull_request,
    user_body,
)
from tests.helpers.platform import fake_platform
from zerknij.core.checks import Check
from zerknij.doctor import run_checks
from zerknij.modules.atlassian.bitbucket import API
from zerknij.modules.atlassian.checks import check_bitbucket
from zerknij.modules.atlassian.config import AtlassianSection
from zerknij.modules.atlassian.secrets import AtlassianSecrets
from zerknij.platform import private_files

SECRETS = AtlassianSecrets(bitbucket=CREDENTIALS)
ALPHA = f"{API}/repositories/{WORKSPACE}/alpha/pullrequests"
BETA = f"{API}/repositories/{WORKSPACE}/beta/pullrequests"


def mock_ok(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API}/user").mock(return_value=httpx.Response(200, json=user_body()))
    respx_mock.get(ALPHA).mock(
        return_value=httpx.Response(200, json=pr_page([pull_request(1), pull_request(2)]))
    )
    respx_mock.get(BETA).mock(return_value=httpx.Response(200, json=pr_page([pull_request(3)])))


async def test_without_section_is_disabled() -> None:
    assert await check_bitbucket(AtlassianSection(), SECRETS) == [
        Check("Bitbucket", True, "wyłączony (brak sekcji atlassian.bitbucket)")
    ]


async def test_without_credentials_is_skipped() -> None:
    config = AtlassianSection(bitbucket=bitbucket_config())
    expected = [Check("Bitbucket", False, "pominięto: brak poświadczeń z secrets.yaml")]
    assert await check_bitbucket(config, None) == expected
    assert await check_bitbucket(config, AtlassianSecrets()) == expected


async def test_counts_prs_across_repos(respx_mock: respx.MockRouter) -> None:
    mock_ok(respx_mock)
    assert await check_bitbucket(AtlassianSection(bitbucket=bitbucket_config()), SECRETS) == [
        Check("Bitbucket", True, "3 PR do review w 2 repo")
    ]


async def test_missing_repo_names_it(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API}/user").mock(return_value=httpx.Response(200, json=user_body()))
    respx_mock.get(ALPHA).mock(return_value=httpx.Response(200, json=pr_page([])))
    respx_mock.get(BETA).mock(return_value=httpx.Response(404, text="SEKRET"))
    assert await check_bitbucket(AtlassianSection(bitbucket=bitbucket_config()), SECRETS) == [
        Check("Bitbucket", False, "Bitbucket demo-ws/beta: HTTP 404")
    ]


async def test_unauthorized_has_hint_and_no_body(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API}/user").mock(return_value=httpx.Response(401, text="SEKRET"))
    (check,) = await check_bitbucket(AtlassianSection(bitbucket=bitbucket_config()), SECRETS)
    assert not check.ok
    assert check.detail.startswith(
        "Bitbucket: HTTP 401, sprawdź atlassian.bitbucket w secrets.yaml"
    )
    assert "SEKRET" not in check.detail


async def test_run_checks_runs_bitbucket_after_dev_repo(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.yaml").write_text(
        f"bitbucket:\n  workspace: {WORKSPACE}\n  repos: [alpha, beta]\n"
        f"claude:\n  ccusage_command: [{tmp_path / 'brak-ccusage'}]\n",
        encoding="utf-8",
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
    mock_ok(respx_mock)
    names = [check.name for check in await run_checks(platform=fake_platform(launcher=object()))]
    # The module's own lines in order; where the module sits is the registry's (`FINAL_ORDER`).
    jira = names.index("Jira")
    assert names[jira : jira + 3] == ["Jira", "dev_repo", "Bitbucket"]
