"""Doctor checks of the Atlassian module: Jira, `dev_repo`, Bitbucket and repo discovery."""

import asyncio
from datetime import UTC, datetime, timedelta

from zerknij.contracts.atlassian import ticket_from_branch
from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.git import GitError, current_branch, remote_url
from zerknij.core.http import make_http_client
from zerknij.core.i18n import Message, Param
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

# Catalog key of the discovery line's name ("Bitbucket: repos with my review (30 days)").
DISCOVERY_NAME = "atlassian.check_name.repo_discovery"
# The `optional_checks` key that `doctor --discover-repos` runs.
DISCOVER_REPOS = "discover-repos"
DISCOVERY_DAYS = 30
DISCOVERY_CONCURRENCY = 4


async def check_jira(atlassian: AtlassianSection, secrets: AtlassianSecrets | None) -> list[Check]:
    """Status names from `atlassian.jira.statuses` and one search (spec §7.4)."""
    jira = atlassian.jira
    if jira is None:
        return [Check("atlassian.check_name.jira", True, "atlassian.check.jira_disabled")]
    credentials = secrets.jira if secrets is not None else None
    if credentials is None:
        return [Check("atlassian.check_name.jira", False, "atlassian.check.skipped_no_credentials")]
    async with make_http_client() as http:
        client = JiraClient(http, api_url=jira.api_url, credentials=credentials)
        try:
            unknown = find_unknown_statuses(jira.statuses, await client.status_names())
        except SourceFailure as exc:
            statuses = Check(
                "atlassian.check_name.jira_statuses",
                False,
                "check.message",
                {"message": exc.message},
            )
        else:
            if unknown:
                statuses = Check(
                    "atlassian.check_name.jira_statuses",
                    False,
                    "check.message",
                    {"message": format_unknown_statuses(unknown)},
                )
            else:
                statuses = Check(
                    "atlassian.check_name.jira_statuses",
                    True,
                    "atlassian.check.jira_statuses_ok",
                    {"count": len(jira.statuses)},
                )
        try:
            issues = await client.search(build_jql(jira.statuses))
        except SourceFailure as exc:
            search = Check(
                "atlassian.check_name.jira", False, "check.message", {"message": exc.message}
            )
        else:
            search = Check(
                "atlassian.check_name.jira",
                True,
                "atlassian.check.jira_search_ok",
                {"count": len(issues), "api_url": jira.api_url},
            )
    return [statuses, search]


async def check_dev_repo(atlassian: AtlassianSection) -> Check:
    """`dev_repo`: branch, ticket from the branch and origin (the `branch.*` actions and
    `"@branch"`).
    """
    if atlassian.dev_repo is None:
        return Check("atlassian.check_name.dev_repo", True, "atlassian.check.no_dev_repo")
    try:
        branch = await current_branch(atlassian.dev_repo)
    except GitError as exc:
        return Check("atlassian.check_name.dev_repo", False, "check.message", {"message": str(exc)})
    ticket = ticket_from_branch(branch, atlassian.branch.pattern) if branch else None
    try:
        remote = parse_bitbucket_remote(await remote_url(atlassian.dev_repo))
    except GitError:  # no origin
        remote = None
    head = (
        Message("atlassian.check.on_branch", {"branch": branch})
        if branch
        else Message("atlassian.check.detached_head")
    )
    params: dict[str, Param] = {"head": head, "ticket": ticket or Message("check.none")}
    if remote is not None:
        params["origin"] = f"{remote.workspace}/{remote.repo}"
        return Check(
            "atlassian.check_name.dev_repo", True, "atlassian.check.dev_repo_origin", params
        )
    if atlassian.bitbucket is not None:
        return Check(
            "atlassian.check_name.dev_repo", False, "atlassian.check.dev_repo_foreign_no_pr", params
        )
    return Check("atlassian.check_name.dev_repo", True, "atlassian.check.dev_repo_foreign", params)


async def check_bitbucket(
    atlassian: AtlassianSection, secrets: AtlassianSecrets | None
) -> list[Check]:
    """One query for PRs to review in every repo from `atlassian.bitbucket.repos` (spec §7.5)."""
    bitbucket = atlassian.bitbucket
    if bitbucket is None:
        return [Check("atlassian.check_name.bitbucket", True, "atlassian.check.bitbucket_disabled")]
    credentials = secrets.bitbucket if secrets is not None else None
    if credentials is None:
        return [
            Check("atlassian.check_name.bitbucket", False, "atlassian.check.skipped_no_credentials")
        ]
    async with make_http_client() as http:
        client = BitbucketClient(http, credentials=credentials)
        try:
            uuid = await client.user_uuid()
            count = 0
            for repo in bitbucket.repos:
                count += len(await client.review_prs(bitbucket.workspace, repo, uuid))
        except SourceFailure as exc:
            return [
                Check(
                    "atlassian.check_name.bitbucket",
                    False,
                    "check.message",
                    {"message": exc.message},
                )
            ]
    return [
        Check(
            "atlassian.check_name.bitbucket",
            True,
            "atlassian.check.bitbucket_ok",
            {"count": count, "repos": len(bitbucket.repos)},
        )
    ]


async def check_repo_discovery(
    atlassian: AtlassianSection,
    secrets: AtlassianSecrets | None,
    *,
    now: datetime | None = None,
) -> Check:
    """Workspace repos with my review in the last 30 days that are not in
    `atlassian.bitbucket.repos`.
    """
    bitbucket = atlassian.bitbucket
    if bitbucket is None:
        return Check(DISCOVERY_NAME, False, "atlassian.check.no_bitbucket_section")
    credentials = secrets.bitbucket if secrets is not None else None
    if credentials is None:
        return Check(DISCOVERY_NAME, False, "atlassian.check.skipped_no_credentials")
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
            return Check(DISCOVERY_NAME, False, "check.message", {"message": exc.message})
        finally:
            # After the first error there is no point in running the remaining queries (the client
            # is closing).
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    found = [slug for slug, hit in zip(slugs, hits, strict=True) if hit]
    if not found:
        return Check(
            DISCOVERY_NAME, True, "atlassian.check.discovery_none", {"days": DISCOVERY_DAYS}
        )
    missing = [slug for slug in found if slug not in bitbucket.repos]
    if missing:
        return Check(
            DISCOVERY_NAME,
            False,
            "atlassian.check.discovery_missing",
            {"found": found, "missing": missing},
        )
    return Check(DISCOVERY_NAME, True, "atlassian.check.discovery_listed", {"found": found})
