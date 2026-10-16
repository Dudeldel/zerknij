"""Atlassian services: Jira search and branch-to-ticket mapping."""

import re
from collections.abc import Sequence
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


# The default `atlassian.branch.ticket_regex`; also the pattern of the standup macro without the
# atlassian module.
DEFAULT_TICKET_REGEX = r"^([A-Z][A-Z0-9]+-\d+)"
# `[0-9]`, not `\d`: `\d` matches Unicode digits (e.g. Arabic-Indic ones), and the key ends up in a
# URL.
TICKET_KEY_PATTERN = r"^[A-Z][A-Z0-9_]+-[0-9]+$"
_TICKET_KEY = re.compile(TICKET_KEY_PATTERN)


def ticket_from_branch(branch: str, regex: re.Pattern[str]) -> str | None:
    """Ticket key from group 1; a result not matching `TICKET_KEY_PATTERN` is `None`."""
    match = regex.search(branch)
    if match is None:
        return None
    key = match.group(1)
    if key is None or _TICKET_KEY.fullmatch(key) is None:
        return None
    return key


class JiraSearch(Protocol):
    available: bool  # False when atlassian.jira is not configured
    site: str | None

    async def search(self, jql: str) -> list[JiraIssue]:
        """Issues parsed like `parse_issues(raw, site)`; raises `SourceFailure`."""
        ...

    async def check_statuses(self, names: Sequence[str]) -> str | None:
        """`None` when every name is a Jira status, otherwise the readable problem (`Jira:
        nieznane nazwy statusów: …` with the closest names); raises `SourceFailure`.
        """
        ...


class BranchInfo(Protocol):
    pattern: re.Pattern[str]  # branch.pattern from the atlassian section

    def ticket_from_branch(self, branch: str) -> str | None: ...

    def branch_actions(self) -> frozenset[str]:
        """The `branch.*` actions this module registered (e.g. `{"branch.open_ticket"}`)."""
        ...


JIRA_SEARCH: ServiceKey[JiraSearch] = ServiceKey("JiraSearch")
BRANCH_INFO: ServiceKey[BranchInfo] = ServiceKey("BranchInfo")
