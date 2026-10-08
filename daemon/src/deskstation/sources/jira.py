"""Temat `jira` (spec §5.4, §7.4): tickety przypisane do mnie w wybranych statusach."""

import difflib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from deskstation.config import JiraConfig
from deskstation.core.clock import TZ
from deskstation.core.errors import SourceFailure
from deskstation.core.events import EventBus
from deskstation.core.seen import SeenStore
from deskstation.core.supervisor import PollingSource
from deskstation.core.topics import ErrorKind
from deskstation.integrations.atlassian import shape_failure
from deskstation.integrations.jira import (
    PARSE_ERROR_EVENT,
    SERVICE,
    JiraClient,
    build_jql,
    issue_url,
)
from deskstation.sources.new_items import announce_new_items

MAX_SUGGESTIONS = 3


class JiraIssue(BaseModel):
    key: str
    summary: str
    status: str
    type: str
    priority: str | None
    project: str
    url: str
    updated_at: datetime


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
    """Nazwy z `wanted`, których nie ma w `known` (dokładnie, wielkość liter i spacje się liczą).

    Podpowiedzi: najpierw nazwy równe po usunięciu białych znaków i zmianie na małe litery
    (`ToDev` -> `To Dev`), potem najbliższe wg `difflib`; bez powtórzeń, najwyżej trzy.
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
    """Komunikat błędu `config`: nazwy z configu i nazwy statusów z Jiry (workflow, nie tickety)."""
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
    """`issues` przycięte do `max_items`; `counts` ze wszystkich ticketów, klucz na każdy status."""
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
            # Zła nazwa statusu po cichu daje pustą listę, więc sprawdzamy ją przed wyszukiwaniem.
            known = await self._client.status_names()
            unknown = find_unknown_statuses(self._config.statuses, known)
            if unknown:
                raise SourceFailure(ErrorKind.CONFIG, format_unknown_statuses(unknown))
            self._statuses_valid = True
        raw = await self._client.search(build_jql(self._config.statuses))
        issues = parse_issues(raw, self._config.site)
        data = build_jira_data(issues, self._config.statuses, self._max_items)
        # Na końcu, bez `await` przed zwrotem: Supervisor publikuje temat w tym samym kroku pętli.
        announce_new_items(
            self._seen, self._events, self.topic, [(i.key, i.summary) for i in issues]
        )
        return data

    def interval(self) -> float:
        return self._config.interval_s
