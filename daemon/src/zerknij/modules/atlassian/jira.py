"""Jira (spec §5.4, §7.4, §9, §10.3): the client, the `jira` topic and the Jira actions.

Error messages go to the `health` topic (visible also while locked), so they are built only
from constants: the service name, the HTTP code and the exception class name. Response content
goes only to the log (`request_json`), and even there without ticket content.

Actions: the client sends only the action name and the ticket key. Addresses are built from the
config and the validated key (`TICKET_KEY_PATTERN`), so nothing from the parameters goes into a
URL unchecked. No `SourceFailure` leaves an action: the registry would turn it into "nieoczekiwany
błąd" (unexpected error).
"""

import difflib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import httpx
import structlog
from pydantic import BaseModel, ConfigDict, Field, field_validator

from zerknij.contracts.atlassian import TICKET_KEY_PATTERN, JiraIssue, JiraSearch, quote_jql
from zerknij.contracts.browser import UrlOpener
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.clock import TZ
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus
from zerknij.core.new_items import announce_new_items
from zerknij.core.seen import SeenStore
from zerknij.core.supervisor import PollingSource, Supervisor
from zerknij.core.topics import ErrorKind
from zerknij.modules.atlassian.branch import branch_ticket
from zerknij.modules.atlassian.client import ResourceNotFound, request_json, shape_failure
from zerknij.modules.atlassian.config import BranchConfig, JiraConfig
from zerknij.modules.atlassian.secrets import AtlassianCredentials
from zerknij.platform.launcher import LaunchError

log = structlog.get_logger(__name__)

# --- Client ---

SERVICE = "Jira"
AUTH_HINT = (
    "sprawdź atlassian.jira w secrets.yaml; token z zakresami wymaga atlassian.jira.api_base"
    " z api.atlassian.com"
)
SEARCH_FIELDS = ["summary", "status", "issuetype", "priority", "project", "updated"]
PAGE_SIZE = 50
PARSE_ERROR_EVENT = "jira_parse_error"
NO_JIRA = "Jira: brak sekcji atlassian.jira w config.yaml"
# Guard against a token loop: 20 pages of 50 is 1000 tickets assigned to one person.
MAX_PAGES = 20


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


# --- The `jira` topic ---

MAX_SUGGESTIONS = 3


class JiraData(BaseModel):
    issues: list[JiraIssue]
    counts: dict[str, int]


@dataclass(frozen=True)
class UnknownStatus:
    name: str
    suggestions: list[str]


def _squash(value: str) -> str:
    return "".join(value.split()).lower()


def find_unknown_statuses(wanted: Sequence[str], known: Iterable[str]) -> list[UnknownStatus]:
    """Names from `wanted` that are not in `known` (exact; case and spaces count).

    Suggestions: first names equal after removing whitespace and lowercasing
    (`ToDev` -> `To Dev`), then the closest by `difflib`; no repeats, at most three.
    """
    known_names = list(dict.fromkeys(known))
    known_set = set(known_names)
    by_lower: dict[str, list[str]] = {}
    for name in known_names:
        by_lower.setdefault(name.lower(), []).append(name)
    unknown: list[UnknownStatus] = []
    for name in dict.fromkeys(wanted):
        if name in known_set:
            continue
        squashed = _squash(name)
        suggestions = [candidate for candidate in known_names if _squash(candidate) == squashed]
        for match in difflib.get_close_matches(
            name.lower(), by_lower, n=MAX_SUGGESTIONS, cutoff=0.6
        ):
            suggestions += [original for original in by_lower[match] if original not in suggestions]
        unknown.append(UnknownStatus(name, suggestions[:MAX_SUGGESTIONS]))
    return unknown


def format_unknown_statuses(unknown: Sequence[UnknownStatus]) -> str:
    """`config` error message: names from the config and status names from Jira (workflow, not
    tickets).
    """
    parts = []
    for item in unknown:
        if item.suggestions:
            closest = ", ".join(f'"{name}"' for name in item.suggestions)
            parts.append(f'"{item.name}" (najbliższe: {closest})')
        else:
            parts.append(f'"{item.name}" (brak podobnych)')
    return f"{SERVICE}: nieznane nazwy statusów: {'; '.join(parts)}"


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("expected str")
    return value


def _parse_issue(raw: dict[str, Any], site: str) -> JiraIssue:
    fields = raw["fields"]
    key = _text(raw["key"])
    priority = fields.get("priority")
    updated = datetime.fromisoformat(_text(fields["updated"]))
    if updated.tzinfo is None:
        raise ValueError("no timezone")
    return JiraIssue(
        key=key,
        summary=_text(fields["summary"]),
        status=_text(fields["status"]["name"]),
        type=_text(fields["issuetype"]["name"]),
        priority=None if priority is None else _text(priority["name"]),
        project=_text(fields["project"]["key"]),
        url=issue_url(site, key),
        updated_at=updated.astimezone(TZ),
    )


def parse_issues(raw: list[dict[str, Any]], site: str) -> list[JiraIssue]:
    try:
        return [_parse_issue(entry, site) for entry in raw]
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT) from exc


def build_jira_data(issues: list[JiraIssue], statuses: Sequence[str], max_items: int) -> JiraData:
    """`issues` trimmed to `max_items`; `counts` from all tickets, a key for every status."""
    counts = dict.fromkeys(statuses, 0)
    for item in issues:
        counts[item.status] = counts.get(item.status, 0) + 1
    return JiraData(issues=issues[:max_items], counts=counts)


class JiraSource(PollingSource):
    topic = "jira"

    def __init__(
        self,
        client: JiraClient,
        config: JiraConfig,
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
        self._statuses_valid = False

    async def poll(self) -> JiraData:
        if not self._statuses_valid:
            # A wrong status name silently gives an empty list, so we check it before searching.
            known = await self._client.status_names()
            unknown = find_unknown_statuses(self._config.statuses, known)
            if unknown:
                raise SourceFailure(ErrorKind.CONFIG, format_unknown_statuses(unknown))
            self._statuses_valid = True
        raw = await self._client.search(build_jql(self._config.statuses))
        issues = parse_issues(raw, self._config.site)
        data = build_jira_data(issues, self._config.statuses, self._max_items)
        # At the very end, no `await` before the return: the Supervisor publishes the topic in the
        # same loop step.
        announce_new_items(
            self._seen, self._events, self.topic, [(i.key, i.summary) for i in issues]
        )
        return data

    def interval(self) -> float:
        return self._config.interval_s


# --- Actions ---

BRANCH_KEY = "@branch"
# The `branch.*` action registered with the Jira actions (`BranchInfo.branch_actions`).
OPEN_TICKET_ACTION = "branch.open_ticket"
MAX_KEY_LENGTH = 32
# `fullmatch`, not `match`: `$` in `re` lets a trailing `\n` through, and the key ends up in a URL
# path.
_KEY = re.compile(TICKET_KEY_PATTERN)

# `Field(pattern=...)` uses the Rust engine, in which `$` means only the end of the text.
TicketKey = Annotated[str, Field(pattern=TICKET_KEY_PATTERN, max_length=MAX_KEY_LENGTH)]


class OpenParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: TicketKey


def _checked_key_or_branch(value: str) -> str:
    if value != BRANCH_KEY and (len(value) > MAX_KEY_LENGTH or _KEY.fullmatch(value) is None):
        raise ValueError("oczekiwany klucz ticketu albo @branch")
    return value


class TransitionsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str

    _check_key = field_validator("key")(_checked_key_or_branch)


class TransitionParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    # Rust regex as above: a trailing `\n` will not pass; `[0-9]`, because `\d` matches Unicode
    # digits.
    transition_id: Annotated[str, Field(pattern=r"^[0-9]{1,10}$")]

    _check_key = field_validator("key")(_checked_key_or_branch)


class NoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _failure_to_error(exc: SourceFailure, key: str) -> ActionError:
    if isinstance(exc, ResourceNotFound):
        return ActionError(
            "not_found", f"{SERVICE}: nie ma ticketu {key} albo brak do niego dostępu"
        )
    return ActionError("failed", exc.message)


def register_jira_actions(
    registry: ActionRegistry,
    *,
    client: JiraClient,
    config: JiraConfig,
    branch: BranchConfig,
    dev_repo: Path | None,
    opener: UrlOpener,
    supervisor: Supervisor,
) -> None:
    async def resolve(key: str) -> str:
        return await branch_ticket(dev_repo, branch.pattern) if key == BRANCH_KEY else key

    async def open_ticket(key: str) -> None:
        try:
            await opener.open(issue_url(config.site, key))
        except LaunchError as exc:
            raise ActionError("failed", str(exc)) from exc

    async def allowed_transitions(key: str) -> list[dict[str, str]]:
        """Ticket transitions after the `transitions_allowed` filter (by transition name)."""
        try:
            entries = await client.transitions(key)
            found = [_parse_transition(entry) for entry in entries]
        except SourceFailure as exc:
            raise _failure_to_error(exc, key) from exc
        except (KeyError, TypeError, AttributeError) as exc:
            raise _failure_to_error(
                shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT), key
            ) from exc
        if config.transitions_allowed:
            found = [item for item in found if item["name"] in config.transitions_allowed]
        return found

    async def open_(params: OpenParams) -> dict[str, Any]:
        await open_ticket(params.key)
        return {}

    async def transitions(params: TransitionsParams) -> dict[str, Any]:
        key = await resolve(params.key)
        return {"key": key, "transitions": await allowed_transitions(key)}

    async def transition(params: TransitionParams) -> dict[str, Any]:
        key = await resolve(params.key)
        chosen = next(
            (item for item in await allowed_transitions(key) if item["id"] == params.transition_id),
            None,
        )
        if chosen is None:
            raise ActionError(
                "not_found",
                f"{SERVICE}: przejście {params.transition_id} nie jest dostępne dla {key}",
            )
        try:
            await client.transition(key, chosen["id"])
        except SourceFailure as exc:
            raise _failure_to_error(exc, key) from exc
        supervisor.refresh("jira")
        return {"key": key, "status": chosen["to_status"]}

    async def open_ticket_from_branch(_params: NoParams) -> dict[str, Any]:
        key = await branch_ticket(dev_repo, branch.pattern)
        await open_ticket(key)
        return {"key": key}

    registry.register("jira.open", OpenParams, open_)
    registry.register("jira.transitions", TransitionsParams, transitions)
    registry.register("jira.transition", TransitionParams, transition)
    registry.register(OPEN_TICKET_ACTION, NoParams, open_ticket_from_branch)


def _parse_transition(entry: Any) -> dict[str, str]:
    """`{id, name, to_status}` from a response entry; a wrong shape is KeyError/TypeError."""
    transition_id, name, to_status = entry["id"], entry["name"], entry["to"]["name"]
    if not all(isinstance(value, str) for value in (transition_id, name, to_status)):
        raise TypeError("transition")
    return {"id": transition_id, "name": name, "to_status": to_status}


# --- The `JiraSearch` service ---


class JiraSearchService:
    """`JiraSearch` for other modules: tickets parsed with the site's addresses.

    Without `atlassian.jira` it is unavailable and `search` is a `config` error.
    """

    def __init__(self, client: JiraClient | None, site: str | None) -> None:
        self._client = client
        self.site: str | None = site
        self.available: bool = client is not None and site is not None

    async def search(self, jql: str) -> list[JiraIssue]:
        if self._client is None or self.site is None:
            raise SourceFailure(ErrorKind.CONFIG, NO_JIRA)
        return parse_issues(await self._client.search(jql), self.site)

    async def check_statuses(self, names: Sequence[str]) -> str | None:
        if self._client is None:
            raise SourceFailure(ErrorKind.CONFIG, NO_JIRA)
        unknown = find_unknown_statuses(names, await self._client.status_names())
        return format_unknown_statuses(unknown) if unknown else None


if TYPE_CHECKING:
    # Enforced by `mypy src`: the service must satisfy the shared contract.
    def _conforms(service: JiraSearchService) -> None:
        _search: JiraSearch = service
