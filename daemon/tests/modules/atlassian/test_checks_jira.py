"""`doctor`: the Jira check (spec §4.4, §7.4)."""

from pathlib import Path

import httpx
import pytest
import respx

from tests.helpers.config import make_config, make_secrets
from tests.helpers.jira_fixtures import (
    ALL_STATUSES,
    CREDENTIALS,
    GATEWAY,
    SITE,
    issue,
    jira_config,
    search_page,
    status_list,
)
from tests.helpers.platform import fake_platform
from zerknij.core.checks import Check
from zerknij.doctor import module_checks, run_checks
from zerknij.modules import browser
from zerknij.modules.atlassian import MODULE
from zerknij.modules.atlassian.checks import check_jira
from zerknij.modules.atlassian.config import AtlassianSection
from zerknij.modules.atlassian.secrets import AtlassianSecrets
from zerknij.platform import private_files
from zerknij.secrets import Secrets

SECRETS = AtlassianSecrets(jira=CREDENTIALS)


def mock_ok(respx_mock: respx.MockRouter, base: str = SITE, tickets: int = 2) -> None:
    respx_mock.get(base + "/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=status_list(ALL_STATUSES))
    )
    respx_mock.post(base + "/rest/api/3/search/jql").mock(
        return_value=httpx.Response(
            200, json=search_page([issue(f"DEMO-{n}") for n in range(1, tickets + 1)])
        )
    )


async def test_without_section_is_disabled() -> None:
    assert await check_jira(AtlassianSection(), SECRETS) == [
        Check("Jira", True, "wyłączona (brak sekcji atlassian.jira)")
    ]


async def test_without_credentials_is_skipped() -> None:
    config = AtlassianSection(jira=jira_config())
    expected = [Check("Jira", False, "pominięto: brak poświadczeń z secrets.yaml")]
    assert await check_jira(config, None) == expected
    assert await check_jira(config, AtlassianSecrets()) == expected


async def test_valid_statuses_and_results(respx_mock: respx.MockRouter) -> None:
    mock_ok(respx_mock)
    checks = await check_jira(AtlassianSection(jira=jira_config()), SECRETS)
    assert checks == [
        Check("Jira: statusy", True, "3 nazw z atlassian.jira.statuses istnieje"),
        Check("Jira", True, f"2 ticketów, API: {SITE}"),
    ]


async def test_gateway_api_is_shown_and_used(respx_mock: respx.MockRouter) -> None:
    mock_ok(respx_mock, GATEWAY)
    checks = await check_jira(AtlassianSection(jira=jira_config(api_base=GATEWAY)), SECRETS)
    assert checks[1] == Check("Jira", True, f"2 ticketów, API: {GATEWAY}")


async def test_unknown_status_name_is_reported_with_suggestion(
    respx_mock: respx.MockRouter,
) -> None:
    mock_ok(respx_mock)
    checks = await check_jira(
        AtlassianSection(jira=jira_config(statuses=["Draft", "ToDev"])), SECRETS
    )
    assert checks[0].name == "Jira: statusy"
    assert not checks[0].ok
    assert checks[0].detail == 'Jira: nieznane nazwy statusów: "ToDev" (najbliższe: "To Dev")'
    assert "SEKRET" not in checks[0].detail


async def test_unauthorized_fails_both_with_auth_message(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(SITE + "/rest/api/3/status").mock(
        return_value=httpx.Response(401, text="SEKRET")
    )
    respx_mock.post(SITE + "/rest/api/3/search/jql").mock(
        return_value=httpx.Response(401, text="SEKRET")
    )
    checks = await check_jira(AtlassianSection(jira=jira_config()), SECRETS)
    assert [check.name for check in checks] == ["Jira: statusy", "Jira"]
    for check in checks:
        assert not check.ok
        assert check.detail.startswith("Jira: HTTP 401, sprawdź atlassian.jira w secrets.yaml")
        assert "SEKRET" not in check.detail


async def test_run_checks_runs_jira_first_in_the_module(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.yaml").write_text(
        f"jira:\n  site: {SITE}\n  statuses: [Draft, To Dev, In Dev]\n"
        f"claude:\n  ccusage_command: [{tmp_path / 'brak-ccusage'}]\n",
        encoding="utf-8",
    )
    secrets_file = config_dir / "secrets.yaml"
    secrets_file.write_text(
        "jira:\n  email: ktos@example.invalid\n  api_token: test-token-jira-123\n", encoding="utf-8"
    )
    private_files.restrict(secrets_file)
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", "unix:path=/nonexistent/ds-system")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent/ds-session")
    mock_ok(respx_mock)
    names = [check.name for check in await run_checks(platform=fake_platform(launcher=object()))]
    # The module's own lines in order; where the module sits is the registry's (`FINAL_ORDER`).
    statuses = names.index("Jira: statusy")
    assert names[statuses : statuses + 4] == ["Jira: statusy", "Jira", "dev_repo", "Bitbucket"]


async def test_module_without_credentials_gives_the_module_line() -> None:
    """Configured Jira and secrets.yaml failed to load: the module is not built (one line).
    Secrets that loaded without the section: the build fails and names the missing section.
    """
    config = make_config(jira=jira_config())
    modules = [browser.MODULE, MODULE]
    checks, optional = await module_checks(
        config, None, fake_platform(launcher=object()), modules, options=["discover-repos"]
    )
    assert checks == [Check("moduł atlassian", False, "pominięto: błąd secrets.yaml")]
    assert optional == []
    checks, optional = await module_checks(
        config, Secrets(), fake_platform(launcher=object()), modules, options=["discover-repos"]
    )
    assert checks == [Check("moduł atlassian", False, "Brak sekcji atlassian.jira w secrets.yaml")]
    assert optional == []


async def test_without_secrets_dev_repo_only_still_runs_the_checks(tmp_path: Path) -> None:
    """A section without jira and bitbucket needs no secrets, so a broken secrets.yaml does not
    skip the module.
    """
    checks, _ = await module_checks(
        make_config(dev_repo=tmp_path),
        None,
        fake_platform(launcher=object()),
        [browser.MODULE, MODULE],
    )
    assert [check.name for check in checks] == ["Jira", "dev_repo", "Bitbucket"]


async def test_module_runs_the_checks_in_order(respx_mock: respx.MockRouter) -> None:
    mock_ok(respx_mock)
    config = make_config(jira=jira_config())
    secrets = make_secrets(jira=CREDENTIALS)
    checks, _ = await module_checks(
        config, secrets, fake_platform(launcher=object()), [browser.MODULE, MODULE]
    )
    assert checks == [
        Check("Jira: statusy", True, "3 nazw z atlassian.jira.statuses istnieje"),
        Check("Jira", True, f"2 ticketów, API: {SITE}"),
        Check(
            "dev_repo",
            True,
            'brak atlassian.dev_repo w config.yaml (akcje branch.* i "@branch" niedostępne)',
        ),
        Check("Bitbucket", True, "wyłączony (brak sekcji atlassian.bitbucket)"),
    ]
