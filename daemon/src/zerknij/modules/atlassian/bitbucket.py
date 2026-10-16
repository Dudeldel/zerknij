"""Bitbucket (spec §5.4, §7.5, §9, §10.3): the client, the `bitbucket` topic and the Bitbucket
actions `bitbucket.open` and `branch.open_pr`.

Error messages go to the `health` topic (visible also while locked), so they are built only
from constants: the service name, the HTTP code, the exception class name and the repo slug
from the config. Response content goes only to the log (`request_json`), and even there
without PR content.

Actions: the client sends only the PR `id` (`<repo>#<number>`). The daemon takes the address to
open from its own state of the `bitbucket` topic or builds it from the `origin` of the `dev_repo`
repo; nothing from the parameters goes into the URL. No `SourceFailure` leaves an action: the
registry would turn it into "nieoczekiwany błąd" (unexpected error).
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

import httpx
import structlog
from pydantic import BaseModel, ConfigDict, Field

from zerknij.contracts.browser import UrlOpener
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.clock import TZ
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus
from zerknij.core.new_items import announce_new_items
from zerknij.core.seen import SeenStore
from zerknij.core.store import StateStore
from zerknij.core.supervisor import PollingSource
from zerknij.modules.atlassian.branch import dev_branch, dev_remote
from zerknij.modules.atlassian.client import (
    ResourceNotFound,
    next_page_url,
    request_json,
    shape_failure,
)
from zerknij.modules.atlassian.config import BitbucketConfig
from zerknij.modules.atlassian.secrets import AtlassianCredentials
from zerknij.platform.launcher import LaunchError

log = structlog.get_logger(__name__)

# --- Client ---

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


# --- The `bitbucket` topic ---

MyState = Literal["none", "approved", "changes_requested"]


class BitbucketReview(BaseModel):
    id: str
    repo: str
    number: int
    title: str
    author: str | None
    source_branch: str
    destination_branch: str
    url: str
    created_at: datetime
    updated_at: datetime
    draft: bool
    my_state: MyState
    approvals: int
    reviewers_count: int
    comment_count: int


class BitbucketData(BaseModel):
    reviews: list[BitbucketReview]


def my_state(participants: list[dict[str, Any]], uuid: str) -> MyState:
    """My decision from `participants` (spec §7.5): `approved` before `changes_requested`."""
    # An entry without `user` (e.g. a deleted account) is not my decision. An entry that is not an
    # object ends in AttributeError, i.e. `internal` in `parse_reviews`.
    mine = [entry for entry in participants if (entry.get("user") or {}).get("uuid") == uuid]
    if any(entry.get("approved") is True for entry in mine):
        return "approved"
    if any(entry.get("state") == "changes_requested" for entry in mine):
        return "changes_requested"
    return "none"


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("expected str")
    return value


def _number(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("expected int")
    return value


def _flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise TypeError("expected bool")
    return value


def _time(value: object) -> datetime:
    parsed = datetime.fromisoformat(_text(value))
    if parsed.tzinfo is None:
        raise ValueError("no timezone")
    return parsed.astimezone(TZ)


def _items(value: object) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError("expected list")
    return value


def _optional(raw: dict[str, Any], key: str, default: object) -> Any:
    """Field value; a missing key and `null` mean the same (`default`). The caller checks the
    type."""
    value = raw.get(key)
    return default if value is None else value


def _parse_review(raw: dict[str, Any], *, workspace: str, repo: str, uuid: str) -> BitbucketReview:
    number = _number(raw["id"])
    author = raw.get("author")
    participants = _items(_optional(raw, "participants", []))
    return BitbucketReview(
        id=f"{repo}#{number}",
        repo=repo,
        number=number,
        title=_text(raw["title"]),
        author=None if author is None else _text(author["display_name"]),
        source_branch=_text(raw["source"]["branch"]["name"]),
        destination_branch=_text(raw["destination"]["branch"]["name"]),
        # From the config, not from the response `links`: a URL from the server response never
        # reaches the browser.
        url=pr_url(workspace, repo, number),
        created_at=_time(raw["created_on"]),
        updated_at=_time(raw["updated_on"]),
        draft=_flag(_optional(raw, "draft", False)),
        my_state=my_state(participants, uuid),
        approvals=sum(1 for entry in participants if entry.get("approved") is True),
        reviewers_count=len(_items(_optional(raw, "reviewers", []))),
        comment_count=_number(_optional(raw, "comment_count", 0)),
    )


def parse_reviews(
    raw: list[dict[str, Any]], *, workspace: str, repo: str, uuid: str
) -> list[BitbucketReview]:
    try:
        return [_parse_review(entry, workspace=workspace, repo=repo, uuid=uuid) for entry in raw]
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT) from exc


class BitbucketSource(PollingSource):
    topic = "bitbucket"

    def __init__(
        self,
        client: BitbucketClient,
        config: BitbucketConfig,
        *,
        max_items: int,
        seen: SeenStore,
        events: EventBus,
    ) -> None:
        self._client = client
        self._config = config
        self._max_items = max_items
        self._seen = seen
        self._events = events
        self._uuid: str | None = None

    async def poll(self) -> BitbucketData:
        if self._uuid is None:
            self._uuid = await self._client.user_uuid()
        workspace = self._config.workspace
        reviews: list[BitbucketReview] = []
        # An error in any repo aborts the read: the topic stays `stale`, never a partial list.
        for repo in self._config.repos:
            raw = await self._client.review_prs(workspace, repo, self._uuid)
            reviews += parse_reviews(raw, workspace=workspace, repo=repo, uuid=self._uuid)
        reviews.sort(key=lambda review: review.updated_at, reverse=True)
        data = BitbucketData(reviews=reviews[: self._max_items])
        # At the very end, no `await` before the return: the Supervisor publishes the topic in the
        # same loop step.
        announce_new_items(self._seen, self._events, self.topic, [(r.id, r.title) for r in reviews])
        return data

    def interval(self) -> float:
        return self._config.interval_s


# --- Actions ---

TOPIC = "bitbucket"
# The `branch.*` action registered with the Bitbucket actions (`BranchInfo.branch_actions`).
OPEN_PR_ACTION = "branch.open_pr"
# pydantic's regex engine (Rust): `$` is only the end of the text (without a trailing `\n`), and
# `[0-9]` instead of `\d`, which matches Unicode digits.
PrId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*#[0-9]{1,10}$")]


class OpenParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: PrId


class NoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


def register_bitbucket_actions(
    registry: ActionRegistry,
    *,
    client: BitbucketClient,
    store: StateStore,
    dev_repo: Path | None,
    opener: UrlOpener,
) -> None:
    async def open_url(url: str, *, match: str | None = None) -> None:
        try:
            await opener.open(url, match=match)
        except LaunchError as exc:
            raise ActionError("failed", str(exc)) from exc

    def known_url(pr_id: str) -> str | None:
        """Address of the PR with the given `id` from the topic (also `stale`); `None` when it is
        not there.
        """
        state = store.get(TOPIC)
        if state is None or state.data is None:
            return None
        for entry in state.data.get("reviews", []):
            if entry.get("id") == pr_id:
                url = entry.get("url")
                return url if isinstance(url, str) else None
        return None

    async def open_(params: OpenParams) -> dict[str, Any]:
        url = known_url(params.id)
        if url is None:
            raise ActionError("not_found", f"Nie ma PR {params.id} w temacie {TOPIC}")
        await open_url(url)
        return {}

    async def open_pr(_params: NoParams) -> dict[str, Any]:
        branch = await dev_branch(dev_repo)
        remote = await dev_remote(dev_repo)
        workspace, repo = remote.workspace, remote.repo
        try:
            numbers = await client.open_prs_for_branch(workspace, repo, branch)
        except ResourceNotFound as exc:
            raise ActionError(
                "not_found", f"Bitbucket: nie ma repo {workspace}/{repo} albo brak do niego dostępu"
            ) from exc
        except SourceFailure as exc:
            raise ActionError("failed", exc.message) from exc
        if numbers:
            await open_url(pr_url(workspace, repo, numbers[0]))
            return {"id": f"{repo}#{numbers[0]}"}
        # The default `match` (origin + path) would hit the page of a new PR of another branch; the
        # full address with `source=<branch>` targets the tab for that branch (decision 1).
        new_url = new_pr_url(workspace, repo, branch)
        await open_url(new_url, match=new_url)
        return {"id": None}

    registry.register("bitbucket.open", OpenParams, open_)
    registry.register(OPEN_PR_ACTION, NoParams, open_pr)
