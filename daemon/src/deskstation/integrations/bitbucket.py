"""Klient Bitbucketa (spec §7.5): uuid użytkownika i PR-y, w których jestem recenzentem.

Komunikaty błędów trafiają do tematu `health` (widocznego także przy blokadzie), więc powstają
tylko ze stałych: nazwy usługi, kodu HTTP, nazwy klasy wyjątku i sluga repo z configu. Treść
odpowiedzi idzie wyłącznie do logu (`request_json`), a i tam bez treści PR-ów.
"""

from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import httpx
import structlog

from deskstation.integrations.atlassian import next_page_url, request_json, shape_failure
from deskstation.secrets import AtlassianCredentials

log = structlog.get_logger(__name__)

API = "https://api.bitbucket.org/2.0"
WEB = "https://bitbucket.org"
SERVICE = "Bitbucket"
AUTH_HINT = "sprawdź bitbucket w secrets.yaml (token API z zakresami Bitbucketa)"
# `+` przed nazwą pola dokłada je do domyślnej odpowiedzi; bez niego `participants` nie wraca.
REVIEW_FIELDS = "+values.participants,+values.reviewers"
PAGE_SIZE = 50
# Zabezpieczenie przed pętlą stron: 20 stron po 50 to 1000 PR-ów w jednym repo.
MAX_PAGES = 20
PARSE_ERROR_EVENT = "bitbucket_parse_error"
# `doctor --discover-repos`: pagelen=100 i najwyżej 50 stron to do 5000 repo w workspace.
REPO_PAGE_SIZE = 100
MAX_REPO_PAGES = 50


def bbql_string(value: str) -> str:
    """Napis w BBQL: w cudzysłowach, `\\` i `"` poprzedzone `\\`."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def pr_url(workspace: str, repo: str, number: int) -> str:
    return f"{WEB}/{workspace}/{repo}/pull-requests/{number}"


def new_pr_url(workspace: str, repo: str, branch: str) -> str:
    """Strona tworzenia PR-a z gałęzi `branch` (nazwa gałęzi zakodowana w zapytaniu)."""
    return f"{WEB}/{workspace}/{repo}/pull-requests/new?" + urlencode({"source": branch})


class BitbucketClient:
    def __init__(self, http: httpx.AsyncClient, *, credentials: AtlassianCredentials) -> None:
        self._http = http
        self._auth = credentials.basic_auth()

    async def user_uuid(self) -> str:
        """Uuid zalogowanego użytkownika (z klamrami, jak zwraca API)."""
        body = await request_json(
            self._http,
            "GET",
            f"{API}/user",
            service=SERVICE,
            auth=self._auth,
            auth_hint=AUTH_HINT,
        )
        try:
            uuid = body["uuid"]
            if not isinstance(uuid, str) or not uuid:
                raise TypeError("uuid")
        except (KeyError, TypeError) as exc:
            raise shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT) from exc
        return uuid

    async def review_prs(self, workspace: str, repo: str, uuid: str) -> list[dict[str, Any]]:
        """Otwarte PR-y repo, w których `uuid` jest recenzentem; strona po stronie (`next`)."""
        service = f"{SERVICE} {workspace}/{repo}"
        url: str | None = f"{API}/repositories/{workspace}/{repo}/pullrequests"
        # Parametry tylko w pierwszym zapytaniu: adres `next` ma już własne i jest użyty bez zmian.
        params: list[tuple[str, str | int]] | None = [
            ("q", f'reviewers.uuid={bbql_string(uuid)} AND state="OPEN"'),
            ("fields", REVIEW_FIELDS),
            ("pagelen", PAGE_SIZE),
        ]
        values: list[dict[str, Any]] = []
        for _ in range(MAX_PAGES):
            if url is None:
                return values
            body = await request_json(
                self._http,
                "GET",
                url,
                service=service,
                auth=self._auth,
                auth_hint=AUTH_HINT,
                params=params,
            )
            params = None
            try:
                page_values = body["values"]
                if not isinstance(page_values, list):
                    raise TypeError("values")
                url = next_page_url(body.get("next"), prefix=f"{API}/", service=SERVICE)
            except (KeyError, TypeError, AttributeError) as exc:
                raise shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT) from exc
            values.extend(page_values)
        if url is not None:
            log.warning("bitbucket_page_limit", repo=repo, pages=MAX_PAGES)
        return values

    async def open_prs_for_branch(self, workspace: str, repo: str, branch: str) -> list[int]:
        """Numery otwartych PR-ów z gałęzi `branch` (pierwsza strona, w kolejności API)."""
        service = f"{SERVICE} {workspace}/{repo}"
        body = await request_json(
            self._http,
            "GET",
            f"{API}/repositories/{workspace}/{repo}/pullrequests",
            service=service,
            auth=self._auth,
            auth_hint=AUTH_HINT,
            params=[("q", f'source.branch.name={bbql_string(branch)} AND state="OPEN"')],
        )
        try:
            numbers: list[int] = []
            for pull in body["values"]:
                number = pull["id"]
                if not isinstance(number, int) or isinstance(number, bool):
                    raise TypeError("id")
                numbers.append(number)
        except (KeyError, TypeError) as exc:
            raise shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT) from exc
        return numbers

    async def workspace_repos(self, workspace: str) -> list[str]:
        """Slugi wszystkich repo workspace'u; strona po stronie (`next`), najwyżej 50 stron."""
        url: str | None = f"{API}/repositories/{workspace}"
        params: list[tuple[str, str | int]] | None = [
            ("pagelen", REPO_PAGE_SIZE),
            ("fields", "values.slug,next"),
        ]
        slugs: list[str] = []
        for _ in range(MAX_REPO_PAGES):
            if url is None:
                return slugs
            body = await request_json(
                self._http,
                "GET",
                url,
                service=f"{SERVICE} {workspace}",
                auth=self._auth,
                auth_hint=AUTH_HINT,
                params=params,
            )
            params = None
            try:
                for entry in body["values"]:
                    slug = entry["slug"]
                    if not isinstance(slug, str):
                        raise TypeError("slug")
                    slugs.append(slug)
                url = next_page_url(body.get("next"), prefix=f"{API}/", service=SERVICE)
            except (KeyError, TypeError, AttributeError) as exc:
                raise shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT) from exc
        if url is not None:
            log.warning("bitbucket_page_limit", workspace=workspace, pages=MAX_REPO_PAGES)
        return slugs

    async def reviewed_since(self, workspace: str, repo: str, uuid: str, since: datetime) -> bool:
        """Czy `uuid` jest recenzentem jakiegoś PR-a repo zmienionego po `since` (każdy stan)."""
        service = f"{SERVICE} {workspace}/{repo}"
        moment = since.astimezone(UTC) if since.tzinfo is not None else since
        # Data bez cudzysłowów: z nimi BBQL jej nie przyjmuje (spec §7.5).
        query = (
            f"reviewers.uuid={bbql_string(uuid)} AND updated_on > {moment:%Y-%m-%dT%H:%M:%S}+00:00"
        )
        body = await request_json(
            self._http,
            "GET",
            f"{API}/repositories/{workspace}/{repo}/pullrequests",
            service=service,
            auth=self._auth,
            auth_hint=AUTH_HINT,
            params=[
                ("q", query),
                ("state", "OPEN"),
                ("state", "MERGED"),
                ("state", "DECLINED"),
                ("pagelen", 1),
            ],
        )
        try:
            values = body["values"]
            if not isinstance(values, list):
                raise TypeError("values")
        except (KeyError, TypeError) as exc:
            raise shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT) from exc
        return bool(values)
