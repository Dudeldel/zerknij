"""Atlassian: Jira tickets, Bitbucket reviews, the `branch.*` actions and their services."""

from collections.abc import Awaitable, Callable, Sequence
from functools import partial
from typing import Any

from zerknij.contracts.atlassian import BRANCH_INFO, JIRA_SEARCH
from zerknij.contracts.browser import URL_OPENER
from zerknij.core.checks import Check
from zerknij.core.modules import (
    DefaultPlacement,
    Module,
    ModuleConfigError,
    ModuleContext,
    ModuleParts,
    TopicSpec,
    WidgetSpec,
    fixed_topics,
)
from zerknij.core.supervisor import PollingSource
from zerknij.modules.atlassian.bitbucket import (
    OPEN_PR_ACTION,
    BitbucketClient,
    BitbucketData,
    BitbucketSource,
    register_bitbucket_actions,
)
from zerknij.modules.atlassian.branch import BranchInfoService
from zerknij.modules.atlassian.checks import (
    DISCOVER_REPOS,
    DISCOVERY_NAME,
    check_bitbucket,
    check_dev_repo,
    check_jira,
    check_repo_discovery,
)
from zerknij.modules.atlassian.config import ATLASSIAN_SECTION, AtlassianSection
from zerknij.modules.atlassian.jira import (
    OPEN_TICKET_ACTION,
    JiraClient,
    JiraData,
    JiraSearchService,
    JiraSource,
    register_jira_actions,
)
from zerknij.modules.atlassian.secrets import AtlassianSecrets
from zerknij.modules.atlassian.setup import SETUP

__all__ = ["ATLASSIAN_SECTION", "DISCOVERY_NAME", "MODULE"]


def _jira_count(data: dict[str, Any]) -> int:
    """Number of all tickets (sum of `counts`), not the length of the trimmed `issues` list."""
    return sum(data["counts"].values())


def _bitbucket_count(data: dict[str, Any]) -> int:
    """Number of PRs in the topic (across all repos from the config)."""
    return len(data["reviews"])


def _listed(check: Callable[[], Awaitable[Check]]) -> Callable[[], Awaitable[Sequence[Check]]]:
    async def run() -> Sequence[Check]:
        return [await check()]

    return run


def _build(ctx: ModuleContext[AtlassianSection, AtlassianSecrets]) -> ModuleParts:
    section = ctx.config
    secrets = ctx.secrets or AtlassianSecrets()
    if section.jira is not None and secrets.jira is None:
        raise ModuleConfigError("Brak sekcji atlassian.jira w secrets.yaml")
    if section.bitbucket is not None and secrets.bitbucket is None:
        raise ModuleConfigError("Brak sekcji atlassian.bitbucket w secrets.yaml")
    opener = ctx.service(URL_OPENER)
    sources: list[PollingSource] = []
    disabled: dict[str, str] = {}
    branch_actions: set[str] = set()
    jira_client: JiraClient | None = None
    if section.jira is not None:
        assert secrets.jira is not None  # checked above
        jira_client = JiraClient(ctx.http(), api_url=section.jira.api_url, credentials=secrets.jira)
        sources.append(
            JiraSource(
                jira_client,
                section.jira,
                max_items=ctx.max_items,
                seen=ctx.seen,
                events=ctx.events,
            )
        )
        register_jira_actions(
            ctx.registry,
            client=jira_client,
            config=section.jira,
            branch=section.branch,
            dev_repo=section.dev_repo,
            opener=opener,
            supervisor=ctx.supervisor,
        )
        branch_actions.add(OPEN_TICKET_ACTION)
    else:
        disabled["jira"] = "Brak sekcji atlassian.jira w config.yaml"
    if section.bitbucket is not None:
        assert secrets.bitbucket is not None  # checked above
        bitbucket_client = BitbucketClient(ctx.http(), credentials=secrets.bitbucket)
        sources.append(
            BitbucketSource(
                bitbucket_client,
                section.bitbucket,
                max_items=ctx.max_items,
                seen=ctx.seen,
                events=ctx.events,
            )
        )
        register_bitbucket_actions(
            ctx.registry,
            client=bitbucket_client,
            store=ctx.store,
            dev_repo=section.dev_repo,
            opener=opener,
        )
        branch_actions.add(OPEN_PR_ACTION)
    else:
        disabled["bitbucket"] = "Brak sekcji atlassian.bitbucket w config.yaml"
    site = section.jira.site if section.jira is not None else None
    return ModuleParts(
        sources=sources,
        services={
            JIRA_SEARCH: JiraSearchService(jira_client, site),
            BRANCH_INFO: BranchInfoService(section.branch.pattern, frozenset(branch_actions)),
        },
        checks=[
            partial(check_jira, section, ctx.secrets),
            _listed(partial(check_dev_repo, section)),
            partial(check_bitbucket, section, ctx.secrets),
        ],
        optional_checks={
            DISCOVER_REPOS: _listed(partial(check_repo_discovery, section, ctx.secrets))
        },
        disabled_topics=disabled,
    )


MODULE: Module[AtlassianSection, AtlassianSecrets] = Module(
    id="atlassian",
    name="Atlassian",
    package=__name__,
    section=ATLASSIAN_SECTION,
    build=_build,
    topics=(
        TopicSpec("jira", JiraData, lock="counter", count=_jira_count),
        TopicSpec("bitbucket", BitbucketData, lock="counter", count=_bitbucket_count),
    ),
    widgets=(
        WidgetSpec(
            "jira",
            fixed_topics("jira"),
            (2, 3),
            (6, 4),
            defaults=(DefaultPlacement("work", 0),),
            icon="confirmation_number",
        ),
        WidgetSpec(
            "bitbucket",
            fixed_topics("bitbucket"),
            (2, 3),
            (6, 4),
            defaults=(DefaultPlacement("work", 1),),
            icon="merge",
        ),
    ),
    requires=(URL_OPENER,),
    provides=(JIRA_SEARCH, BRANCH_INFO),
    setup=SETUP,
)
