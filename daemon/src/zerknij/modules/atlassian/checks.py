"""Doctor checks of the Atlassian module: Jira, `dev_repo`, Bitbucket and repo discovery."""

import asyncio
from datetime import UTC, datetime, timedelta

from zerknij.contracts.atlassian import ticket_from_branch
from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.git import GitError, current_branch, remote_url
from zerknij.core.http import make_http_client
from zerknij.modules.atlassian.bitbucket import BitbucketClient
from zerknij.modules.atlassian.branch import parse_bitbucket_remote
from zerknij.modules.atlassian.config import AtlassianSection
from zerknij.modules.atlassian.jira import (
    JiraClient,
    build_jql,
    find_unknown_statuses,
    format_unknown_statuses,
)
from zerknij.modules.atlassian.secrets import AtlassianSecrets

DISCOVERY_NAME = "Bitbucket: repo z review (30 dni)"
# The `optional_checks` key that `doctor --discover-repos` runs.
DISCOVER_REPOS = "discover-repos"
DISCOVERY_DAYS = 30
DISCOVERY_CONCURRENCY = 4


async def check_jira(atlassian: AtlassianSection, secrets: AtlassianSecrets | None) -> list[Check]:
    """Status names from `atlassian.jira.statuses` and one search (spec §7.4)."""
    jira = atlassian.jira
    if jira is None:
        return [Check.plain("Jira", True, "wyłączona (brak sekcji atlassian.jira)")]
    credentials = secrets.jira if secrets is not None else None
    if credentials is None:
        return [Check.plain("Jira", False, "pominięto: brak poświadczeń z secrets.yaml")]
    async with make_http_client() as http:
        client = JiraClient(http, api_url=jira.api_url, credentials=credentials)
        try:
            unknown = find_unknown_statuses(jira.statuses, await client.status_names())
        except SourceFailure as exc:
            statuses = Check.plain("Jira: statusy", False, exc.message)
        else:
            if unknown:
                statuses = Check.plain("Jira: statusy", False, format_unknown_statuses(unknown))
            else:
                detail = f"{len(jira.statuses)} nazw z atlassian.jira.statuses istnieje"
                statuses = Check.plain("Jira: statusy", True, detail)
        try:
            issues = await client.search(build_jql(jira.statuses))
        except SourceFailure as exc:
            search = Check.plain("Jira", False, exc.message)
        else:
            search = Check.plain("Jira", True, f"{len(issues)} ticketów, API: {jira.api_url}")
    return [statuses, search]


async def check_dev_repo(atlassian: AtlassianSection) -> Check:
    """`dev_repo`: branch, ticket from the branch and origin (the `branch.*` actions and
    `"@branch"`).
    """
    name = "dev_repo"
    if atlassian.dev_repo is None:
        return Check.plain(
            name,
            True,
            'brak atlassian.dev_repo w config.yaml (akcje branch.* i "@branch" niedostępne)',
        )
    try:
        branch = await current_branch(atlassian.dev_repo)
    except GitError as exc:
        return Check.plain(name, False, str(exc))
    ticket = ticket_from_branch(branch, atlassian.branch.pattern) if branch else None
    try:
        remote = parse_bitbucket_remote(await remote_url(atlassian.dev_repo))
    except GitError:  # no origin
        remote = None
    detail = f"{f'gałąź {branch}' if branch else 'odłączony HEAD'}, ticket {ticket or 'brak'}, "
    if remote is not None:
        return Check.plain(name, True, f"{detail}origin: {remote.workspace}/{remote.repo}")
    detail += "origin poza Bitbucketem"
    if atlassian.bitbucket is not None:
        return Check.plain(name, False, f"{detail}; branch.open_pr nie zadziała")
    return Check.plain(name, True, detail)


async def check_bitbucket(
    atlassian: AtlassianSection, secrets: AtlassianSecrets | None
) -> list[Check]:
    """One query for PRs to review in every repo from `atlassian.bitbucket.repos` (spec §7.5)."""
    bitbucket = atlassian.bitbucket
    if bitbucket is None:
        return [Check.plain("Bitbucket", True, "wyłączony (brak sekcji atlassian.bitbucket)")]
    credentials = secrets.bitbucket if secrets is not None else None
    if credentials is None:
        return [Check.plain("Bitbucket", False, "pominięto: brak poświadczeń z secrets.yaml")]
    async with make_http_client() as http:
        client = BitbucketClient(http, credentials=credentials)
        try:
            uuid = await client.user_uuid()
            count = 0
            for repo in bitbucket.repos:
                count += len(await client.review_prs(bitbucket.workspace, repo, uuid))
        except SourceFailure as exc:
            return [Check.plain("Bitbucket", False, exc.message)]
    return [Check.plain("Bitbucket", True, f"{count} PR do review w {len(bitbucket.repos)} repo")]


async def check_repo_discovery(
    atlassian: AtlassianSection,
    secrets: AtlassianSecrets | None,
    *,
    now: datetime | None = None,
) -> Check:
    """Workspace repos with my review in the last 30 days that are not in
    `atlassian.bitbucket.repos`.
    """
    name = DISCOVERY_NAME
    bitbucket = atlassian.bitbucket
    if bitbucket is None:
        return Check.plain(name, False, "pominięto: brak sekcji atlassian.bitbucket w config.yaml")
    credentials = secrets.bitbucket if secrets is not None else None
    if credentials is None:
        return Check.plain(name, False, "pominięto: brak poświadczeń z secrets.yaml")
    since = (now or datetime.now(UTC)).astimezone(UTC) - timedelta(days=DISCOVERY_DAYS)
    limit = asyncio.Semaphore(DISCOVERY_CONCURRENCY)
    async with make_http_client() as http:
        client = BitbucketClient(http, credentials=credentials)

        async def reviewed(repo: str, uuid: str) -> bool:
            async with limit:
                return await client.reviewed_since(bitbucket.workspace, repo, uuid, since)

        tasks: list[asyncio.Task[bool]] = []
        try:
            uuid = await client.user_uuid()
            slugs = sorted(await client.workspace_repos(bitbucket.workspace))
            tasks = [asyncio.create_task(reviewed(slug, uuid)) for slug in slugs]
            hits = await asyncio.gather(*tasks)
        except SourceFailure as exc:
            return Check.plain(name, False, exc.message)
        finally:
            # After the first error there is no point in running the remaining queries (the client
            # is closing).
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    found = [slug for slug, hit in zip(slugs, hits, strict=True) if hit]
    if not found:
        return Check.plain(name, True, f"brak repo z review w {DISCOVERY_DAYS} dniach")
    detail = f"repo z review: {', '.join(found)}"
    missing = [slug for slug in found if slug not in bitbucket.repos]
    if missing:
        return Check.plain(
            name, False, f"{detail}; brak w atlassian.bitbucket.repos: {', '.join(missing)}"
        )
    return Check.plain(name, True, f"{detail}; wszystkie w atlassian.bitbucket.repos")
