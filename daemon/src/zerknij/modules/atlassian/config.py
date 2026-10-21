"""The `atlassian` config section (spec §13): Jira, Bitbucket, the working repo and branches."""

import re
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, field_validator

from zerknij.contracts.atlassian import DEFAULT_TICKET_REGEX
from zerknij.core.model import Strict, custom_error
from zerknij.core.sections import SectionSpec
from zerknij.modules.atlassian.secrets import AtlassianSecrets

# The Bitbucket slug ends up in a URL path, so no `/`, `..` or question marks.
_SLUG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*", re.ASCII)


def _https_base_url(value: str) -> str:
    """Base address `https://host[/path]` without query, fragment and trailing `/`."""
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or "?" in value or "#" in value:
        raise custom_error(
            "atlassian.error.https_base_url",
            "musi być adresem https://host[/ścieżka], bez zapytania i fragmentu",
        )
    return value.rstrip("/")


class JiraConfig(Strict):
    site: str
    api_base: str | None = None
    statuses: list[str]
    interval_s: float = Field(default=60, ge=30)
    transitions_allowed: list[str] = Field(default_factory=list)

    @property
    def api_url(self) -> str:
        """API address: `api_base` (gateway for a scoped token) or `site`."""
        return self.api_base or self.site

    @field_validator("site", "api_base")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        return None if value is None else _https_base_url(value)

    @field_validator("statuses")
    @classmethod
    def _check_statuses(cls, value: list[str]) -> list[str]:
        if not value or any(not status.strip() for status in value):
            raise custom_error(
                "atlassian.error.statuses", "statuses musi być niepustą listą niepustych napisów"
            )
        return value


class BitbucketConfig(Strict):
    workspace: str
    repos: list[str]
    interval_s: float = Field(default=120, ge=60)

    @field_validator("workspace")
    @classmethod
    def _check_workspace(cls, value: str) -> str:
        if not _SLUG_RE.fullmatch(value):
            raise custom_error(
                "atlassian.error.workspace_slug",
                "workspace musi być slugiem (litery, cyfry, _ . -)",
            )
        return value

    @field_validator("repos")
    @classmethod
    def _check_repos(cls, value: list[str]) -> list[str]:
        if not value:
            raise custom_error("atlassian.error.repos_empty", "repos musi być niepustą listą")
        if any(not _SLUG_RE.fullmatch(repo) for repo in value):
            raise custom_error(
                "atlassian.error.repo_slug", "każde repo musi być slugiem (litery, cyfry, _ . -)"
            )
        if len(set(value)) != len(value):
            raise custom_error("atlassian.error.repo_duplicate", "repo powtarza się na liście")
        return value


class BranchConfig(Strict):
    ticket_regex: str = DEFAULT_TICKET_REGEX

    @property
    def pattern(self) -> re.Pattern[str]:
        """Compiled pattern; the ticket key is group 1."""
        return re.compile(self.ticket_regex)

    @field_validator("ticket_regex")
    @classmethod
    def _check_ticket_regex(cls, value: str) -> str:
        try:
            compiled = re.compile(value)
        except re.error as exc:
            raise custom_error(
                "atlassian.error.regex_invalid",
                "niepoprawne wyrażenie regularne: {reason}",
                reason=exc.msg,
            ) from exc
        if compiled.groups < 1:
            raise custom_error(
                "atlassian.error.ticket_regex_group",
                "wyrażenie musi mieć grupę z kluczem ticketu, np. ^([A-Z]+-\\d+)",
            )
        return value


class AtlassianSection(Strict):
    """Jira, Bitbucket and the working repo of this machine (`branch.*` actions)."""

    jira: JiraConfig | None = None
    bitbucket: BitbucketConfig | None = None
    dev_repo: Path | None = None
    branch: BranchConfig = Field(default_factory=BranchConfig)

    @field_validator("dev_repo")
    @classmethod
    def _expand_dev_repo(cls, value: Path | None) -> Path | None:
        return None if value is None else value.expanduser()


def _required_secrets(section: AtlassianSection) -> tuple[str, ...]:
    return tuple(
        name
        for name, value in (("jira", section.jira), ("bitbucket", section.bitbucket))
        if value is not None
    )


ATLASSIAN_SECTION: SectionSpec[AtlassianSection, AtlassianSecrets] = SectionSpec(
    id="atlassian",
    model=AtlassianSection,
    secrets_model=AtlassianSecrets,
    required_secrets=_required_secrets,
)
