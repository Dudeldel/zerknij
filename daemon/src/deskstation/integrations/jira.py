"""Klient Jiry (spec §7.4): wyszukiwanie ticketów i lista nazw statusów.

Komunikaty błędów trafiają do tematu `health` (widocznego także przy blokadzie), więc powstają
tylko ze stałych: nazwy usługi, kodu HTTP i nazwy klasy wyjątku. Treść odpowiedzi idzie
wyłącznie do logu (`request_json`), a i tam bez treści ticketów.
"""

from collections.abc import Sequence
from typing import Any

import httpx
import structlog

from deskstation.integrations.atlassian import request_json, shape_failure
from deskstation.secrets import AtlassianCredentials

log = structlog.get_logger(__name__)

SERVICE = "Jira"
AUTH_HINT = (
    "sprawdź jira w secrets.yaml; token z zakresami wymaga jira.api_base z api.atlassian.com"
)
SEARCH_FIELDS = ["summary", "status", "issuetype", "priority", "project", "updated"]
PAGE_SIZE = 50
PARSE_ERROR_EVENT = "jira_parse_error"
# Zabezpieczenie przed pętlą tokenów: 20 stron po 50 to 1000 ticketów przypisanych do jednej osoby.
MAX_PAGES = 20


def quote_jql(value: str) -> str:
    """Wartość jako napis w cudzysłowie JQL (cudzysłów i ukośnik z ucieczką)."""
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
        """Tickety z `jql` strona po stronie (`nextPageToken`), najwyżej MAX_PAGES stron."""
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
        """Nazwy statusów z `GET /status`, bez powtórzeń, w kolejności pierwszego wystąpienia."""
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
        """Dostępne przejścia ticketu (surowe wpisy `transitions`); 404 to `ResourceNotFound`."""
        raw = await self._request("GET", f"/rest/api/3/issue/{key}/transitions")
        try:
            entries = raw["transitions"]
            if not isinstance(entries, list):
                raise TypeError("transitions")
        except (KeyError, TypeError) as exc:
            raise shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT) from exc
        return entries

    async def transition(self, key: str, transition_id: str) -> None:
        """Wykonuje przejście; Jira odpowiada 204 bez treści."""
        await self._request(
            "POST",
            f"/rest/api/3/issue/{key}/transitions",
            json={"transition": {"id": transition_id}},
        )
