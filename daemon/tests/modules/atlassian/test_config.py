"""M2 config sections (spec §13): jira, bitbucket, dev_repo, branch."""

from pathlib import Path

import pytest
from pydantic import SecretStr

from tests.helpers.config import make_secrets
from tests.test_app import NO_BUS, make_daemon
from zerknij.config import ConfigError, load_config
from zerknij.modules.atlassian.config import (
    ATLASSIAN_SECTION,
    AtlassianSection,
    BranchConfig,
    JiraConfig,
)
from zerknij.modules.atlassian.secrets import AtlassianCredentials

pytestmark = pytest.mark.linux_only

REPO = Path(__file__).parents[3]
SITE = "https://demo.atlassian.net"
GATEWAY = "https://api.atlassian.com/ex/jira/00000000-0000-0000-0000-000000000000"
JIRA = "jira:\n  site: https://demo.atlassian.net\n  statuses: [Draft, To Dev]\n"
BITBUCKET = "bitbucket:\n  workspace: demo-ws\n  repos: [alpha, beta]\n"


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def config_error(tmp_path: Path, text: str) -> str:
    with pytest.raises(ConfigError) as info:
        load_config(write(tmp_path, text))
    return str(info.value)


def test_defaults_without_m2_sections(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, ""))
    assert config.section(ATLASSIAN_SECTION) is None
    # An absent section reads as the defaults of the atlassian section.
    branch = AtlassianSection().branch
    assert branch.ticket_regex == r"^([A-Z][A-Z0-9]+-\d+)"
    match = branch.pattern.match("DEMO-101-opis")
    assert match is not None and match.group(1) == "DEMO-101"


def test_jira_without_api_base_uses_site(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, JIRA))
    atlassian = config.section(ATLASSIAN_SECTION)
    assert atlassian.jira is not None
    assert atlassian.jira.site == SITE
    assert atlassian.jira.api_base is None
    assert atlassian.jira.api_url == SITE
    assert atlassian.jira.statuses == ["Draft", "To Dev"]
    assert atlassian.jira.interval_s == 60
    assert atlassian.jira.transitions_allowed == []


def test_jira_trailing_slashes_are_stripped(tmp_path: Path) -> None:
    text = f"jira:\n  site: {SITE}/\n  api_base: {GATEWAY}/\n  statuses: [Draft]\n"
    config = load_config(write(tmp_path, text))
    atlassian = config.section(ATLASSIAN_SECTION)
    assert atlassian.jira is not None
    assert atlassian.jira.site == SITE
    assert atlassian.jira.api_url == GATEWAY


@pytest.mark.parametrize(
    "url",
    [
        "http://demo.atlassian.net",
        "ftp://demo.atlassian.net",
        "demo.atlassian.net",
        "https://",
        "https:///ścieżka",
        "https://demo.atlassian.net/?x=1",
        "https://demo.atlassian.net?",
        "https://demo.atlassian.net/#frag",
    ],
)
def test_jira_site_must_be_https_with_host(tmp_path: Path, url: str) -> None:
    message = config_error(tmp_path, f"jira:\n  site: '{url}'\n  statuses: [Draft]\n")
    assert "jira.site" in message


def test_jira_api_base_must_be_https(tmp_path: Path) -> None:
    text = f"jira:\n  site: {SITE}\n  api_base: http://api.atlassian.com\n  statuses: [Draft]\n"
    assert "jira.api_base" in config_error(tmp_path, text)


@pytest.mark.parametrize("statuses", ["[]", "['']", "[Draft, '']", "['  ']"])
def test_jira_statuses_must_be_nonempty_strings(tmp_path: Path, statuses: str) -> None:
    message = config_error(tmp_path, f"jira:\n  site: {SITE}\n  statuses: {statuses}\n")
    assert "jira.statuses" in message


def test_jira_interval_minimum(tmp_path: Path) -> None:
    text = f"jira:\n  site: {SITE}\n  statuses: [Draft]\n  interval_s: 29\n"
    assert "jira.interval_s" in config_error(tmp_path, text)


def test_jira_unknown_key_is_error(tmp_path: Path) -> None:
    assert "jira.statusy" in config_error(tmp_path, JIRA + "  statusy: [Draft]\n")


def test_jira_transitions_allowed(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, JIRA + "  transitions_allowed: [Do testów]\n"))
    atlassian = config.section(ATLASSIAN_SECTION)
    assert atlassian.jira is not None
    assert atlassian.jira.transitions_allowed == ["Do testów"]


def test_bitbucket_section(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, BITBUCKET))
    atlassian = config.section(ATLASSIAN_SECTION)
    assert atlassian.bitbucket is not None
    assert atlassian.bitbucket.workspace == "demo-ws"
    assert atlassian.bitbucket.repos == ["alpha", "beta"]
    assert atlassian.bitbucket.interval_s == 120


@pytest.mark.parametrize(
    ("repos", "key"),
    [
        ('["../x"]', "bitbucket.repos"),
        ('["alpha", "alpha"]', "bitbucket.repos"),
        ("[]", "bitbucket.repos"),
        ('["a/b"]', "bitbucket.repos"),
        ('[".hidden"]', "bitbucket.repos"),
        ('["alpha?x=1"]', "bitbucket.repos"),
    ],
)
def test_bitbucket_repos_must_be_unique_slugs(tmp_path: Path, repos: str, key: str) -> None:
    text = f"bitbucket:\n  workspace: demo-ws\n  repos: {repos}\n"
    assert key in config_error(tmp_path, text)


@pytest.mark.parametrize("workspace", ["../x", "demo ws", "", "-demo"])
def test_bitbucket_workspace_must_be_slug(tmp_path: Path, workspace: str) -> None:
    text = f"bitbucket:\n  workspace: '{workspace}'\n  repos: [alpha]\n"
    assert "bitbucket.workspace" in config_error(tmp_path, text)


def test_bitbucket_interval_minimum(tmp_path: Path) -> None:
    assert "bitbucket.interval_s" in config_error(tmp_path, BITBUCKET + "  interval_s: 59\n")


@pytest.mark.parametrize("regex", ["(", r"^[A-Z]+-\d+"])
def test_branch_ticket_regex_must_compile_with_group(tmp_path: Path, regex: str) -> None:
    message = config_error(tmp_path, f"branch:\n  ticket_regex: '{regex}'\n")
    assert "branch.ticket_regex" in message


def test_branch_custom_regex(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, "branch:\n  ticket_regex: 'feature/([A-Z]+-\\d+)'\n"))
    atlassian = config.section(ATLASSIAN_SECTION)
    match = atlassian.branch.pattern.match("feature/DEMO-101")
    assert match is not None and match.group(1) == "DEMO-101"


def test_dev_repo_expands_home(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, "dev_repo: ~/repo\n"))
    atlassian = config.section(ATLASSIAN_SECTION)
    assert atlassian.dev_repo == Path.home() / "repo"
    assert "~" not in str(atlassian.dev_repo)


def test_dev_repo_existence_is_not_checked(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, f"dev_repo: {tmp_path / 'nie-ma'}\n"))
    atlassian = config.section(ATLASSIAN_SECTION)
    assert atlassian.dev_repo == tmp_path / "nie-ma"


def test_example_config_has_m2_sections() -> None:
    config = load_config(REPO / "config.example.yaml")
    atlassian = config.section(ATLASSIAN_SECTION)
    assert atlassian.jira is not None
    assert atlassian.jira.site == "https://demo.atlassian.net"
    assert atlassian.jira.statuses == ["Draft", "To Dev", "In Dev"]
    assert atlassian.jira.interval_s == 60
    assert atlassian.jira.transitions_allowed == []
    assert atlassian.bitbucket is not None
    assert (atlassian.bitbucket.workspace, atlassian.bitbucket.repos) == (
        "demo-ws",
        ["alpha", "beta"],
    )
    assert atlassian.bitbucket.interval_s == 120
    assert atlassian.dev_repo == Path("/home/user/work/app")
    assert atlassian.branch == BranchConfig()


def test_make_daemon_passes_jira_section(tmp_path: Path) -> None:
    jira = JiraConfig(site=SITE, statuses=["Draft"])
    secrets = make_secrets(
        jira=AtlassianCredentials(
            email="ktos@example.invalid", api_token=SecretStr("test-token-abcdef123")
        )
    )
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", jira=jira, secrets=secrets)
    try:
        atlassian = daemon.config.section(ATLASSIAN_SECTION)
        assert atlassian is not None and atlassian.jira == jira
        credentials = daemon.secrets.section(ATLASSIAN_SECTION)
        assert credentials is not None and credentials.jira is not None
        assert credentials.jira.email == "ktos@example.invalid"
    finally:
        daemon.db.close()
