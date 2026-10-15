"""Jira client (spec §7.4): ticket search and the list of status names.

Error messages go to the `health` topic (visible also while locked), so they are built only
from constants: the service name, the HTTP code and the exception class name. Response content
goes only to the log (`request_json`), and even there without ticket content.
"""

from collections.abc import Sequence
from typing import Any

import httpx
import structlog

from zerknij.integrations.atlassian import request_json, shape_failure
from zerknij.secrets import AtlassianCredentials

log = structlog.get_logger(__name__)

SERVICE = "Jira"
AUTH_HINT = (
    "sprawdź atlassian.jira w secrets.yaml; token z zakresami wymaga atlassian.jira.api_base"
    " z api.atlassian.com"
)
SEARCH_FIELDS = ["summary", "status", "issuetype", "priority", "project", "updated"]
PAGE_SIZE = 50
PARSE_ERROR_EVENT = "jira_parse_error"
# Guard against a token loop: 20 pages of 50 is 1000 tickets assigned to one person.
MAX_PAGES = 20


def quote_jql(value: str) -> str:
    """Value as a quoted JQL string (quote and backslash escaped)."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def build_jql(statuses: Sequence[str]) -> str:
    names = ", ".join(quote_jql(status) for status in statuses)
    return f"assignee = currentUser() AND status IN ({names}) ORDER BY updated DESC"


def issue_url(site: str, key: str) -> str:
    return f"{site}/browse/{key}"


class JiraClient:
    def __init__(
        self, http: httpx.AsyncClient, *, api_url: str, credentials: AtlassianCredentials
    ) -> None:
        self._http = http
        self._api_url = api_url
        self._auth = credentials.basic_auth()

    async def _request(self, method: str, path: str, *, json: Any = None) -> Any:
        return await request_json(
            self._http,
            method,
            f"{self._api_url}{path}",
            service=SERVICE,
            auth=self._auth,
            auth_hint=AUTH_HINT,
            json=json,
        )

    async def search(self, jql: str) -> list[dict[str, Any]]:
        """Tickets from `jql` page by page (`nextPageToken`), at most MAX_PAGES pages."""
        issues: list[dict[str, Any]] = []
        token: str | None = None
        for _ in range(MAX_PAGES):
            body: dict[str, Any] = {"jql": jql, "fields": SEARCH_FIELDS, "maxResults": PAGE_SIZE}
            if token:
                body["nextPageToken"] = token
            page = await self._request("POST", "/rest/api/3/search/jql", json=body)
            try:
                page_issues = page["issues"]
                if not isinstance(page_issues, list):
                    raise TypeError("issues")
                token = page.get("nextPageToken")
                if token is not None and not isinstance(token, str):
                    raise TypeError("nextPageToken")
                last = page.get("isLast") is True
            except (KeyError, TypeError, AttributeError) as exc:
                raise shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT) from exc
            issues.extend(page_issues)
            if not token or last:
                return issues
        log.warning("jira_page_limit", pages=MAX_PAGES)
        return issues

    async def status_names(self) -> list[str]:
        """Status names from `GET /status`, without repeats, in order of first occurrence."""
        raw = await self._request("GET", "/rest/api/3/status")
        if not isinstance(raw, list):
            raise shape_failure(TypeError("status"), service=SERVICE, event=PARSE_ERROR_EVENT)
        names = [
            entry["name"]
            for entry in raw
            if isinstance(entry, dict) and isinstance(entry.get("name"), str)
        ]
        return list(dict.fromkeys(names))

    async def transitions(self, key: str) -> list[dict[str, Any]]:
        """Available ticket transitions (raw `transitions` entries); 404 is `ResourceNotFound`."""
        raw = await self._request("GET", f"/rest/api/3/issue/{key}/transitions")
        try:
            entries = raw["transitions"]
            if not isinstance(entries, list):
                raise TypeError("transitions")
        except (KeyError, TypeError) as exc:
            raise shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT) from exc
        return entries

    async def transition(self, key: str, transition_id: str) -> None:
        """Performs a transition; Jira replies 204 with no content."""
        await self._request(
            "POST",
            f"/rest/api/3/issue/{key}/transitions",
            json={"transition": {"id": transition_id}},
        )
