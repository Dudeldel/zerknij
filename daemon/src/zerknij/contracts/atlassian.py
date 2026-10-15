"""Atlassian services: Jira search and branch-to-ticket mapping."""

import re
from datetime import datetime
from typing import Protocol

from pydantic import BaseModel

from zerknij.core.modules import ServiceKey


class JiraIssue(BaseModel):
    key: str
    summary: str
    status: str
    type: str
    priority: str | None
    project: str
    url: str
    updated_at: datetime


def quote_jql(value: str) -> str:
    """Value as a quoted JQL string (quote and backslash escaped)."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


class JiraSearch(Protocol):
    available: bool  # False when atlassian.jira is not configured
    site: str | None

    async def search(self, jql: str) -> list[JiraIssue]:
        """Issues parsed like `parse_issues(raw, site)`; raises `SourceFailure`."""
        ...


class BranchInfo(Protocol):
    pattern: re.Pattern[str]  # branch.pattern from the atlassian section

    def ticket_from_branch(self, branch: str) -> str | None: ...

    def branch_actions(self) -> frozenset[str]:
        """The `branch.*` actions this module registered (e.g. `{"branch.open_ticket"}`)."""
        ...


JIRA_SEARCH: ServiceKey[JiraSearch] = ServiceKey("JiraSearch")
BRANCH_INFO: ServiceKey[BranchInfo] = ServiceKey("BranchInfo")
