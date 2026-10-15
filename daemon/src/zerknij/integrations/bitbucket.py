"""Bitbucket client (spec §7.5): the user uuid and PRs where I am a reviewer.

Error messages go to the `health` topic (visible also while locked), so they are built only
from constants: the service name, the HTTP code, the exception class name and the repo slug
from the config. Response content goes only to the log (`request_json`), and even there
without PR content.
"""

from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import httpx
import structlog

from zerknij.integrations.atlassian import next_page_url, request_json, shape_failure
from zerknij.secrets import AtlassianCredentials

log = structlog.get_logger(__name__)

API = "https://api.bitbucket.org/2.0"
WEB = "https://bitbucket.org"
SERVICE = "Bitbucket"
AUTH_HINT = "sprawdź atlassian.bitbucket w secrets.yaml (token API z zakresami Bitbucketa)"
# `+` before a field name adds it to the default response; without it `participants` does not
# come back.
REVIEW_FIELDS = "+values.participants,+values.reviewers"
PAGE_SIZE = 50
# Guard against a page loop: 20 pages of 50 is 1000 PRs in one repo.
MAX_PAGES = 20
PARSE_ERROR_EVENT = "bitbucket_parse_error"
# `doctor --discover-repos`: pagelen=100 and at most 50 pages is up to 5000 repos in a workspace.
REPO_PAGE_SIZE = 100
MAX_REPO_PAGES = 50


def bbql_string(value: str) -> str:
    """A BBQL string: in quotes, `\\` and `"` preceded by `\\`."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def pr_url(workspace: str, repo: str, number: int) -> str:
    return f"{WEB}/{workspace}/{repo}/pull-requests/{number}"


def new_pr_url(workspace: str, repo: str, branch: str) -> str:
    """PR creation page from branch `branch` (the branch name is encoded in the query)."""
    return f"{WEB}/{workspace}/{repo}/pull-requests/new?" + urlencode({"source": branch})


class BitbucketClient:
    def __init__(self, http: httpx.AsyncClient, *, credentials: AtlassianCredentials) -> None:
        self._http = http
        self._auth = credentials.basic_auth()

    async def user_uuid(self) -> str:
        """Uuid of the logged-in user (with braces, as the API returns it)."""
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
        """Open PRs of a repo where `uuid` is a reviewer; page by page (`next`)."""
        service = f"{SERVICE} {workspace}/{repo}"
        url: str | None = f"{API}/repositories/{workspace}/{repo}/pullrequests"
        # Parameters only in the first request: the `next` URL already has its own and is used
        # unchanged.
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
        """Numbers of open PRs from branch `branch` (first page, in API order)."""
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
        """Slugs of all repos in the workspace; page by page (`next`), at most 50 pages."""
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
        """Whether `uuid` is a reviewer of any repo PR changed after `since` (any state)."""
        service = f"{SERVICE} {workspace}/{repo}"
        moment = since.astimezone(UTC) if since.tzinfo is not None else since
        # A date without quotes: with them BBQL does not accept it (spec §7.5).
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
