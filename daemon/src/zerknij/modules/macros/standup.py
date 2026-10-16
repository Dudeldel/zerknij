"""Built-in `standup` macro (spec §10.3): Jira (done, in progress) and pushes from `git log`.

External errors do not interrupt the macro (decision 2026-10-05): they go to `warnings` and to the
"Uwagi:" section in `text`. Warning messages consist only of constants, repo names from the config
and codes (§11), because `macro.finished` and logs must not carry ticket or commit content.
"""

import asyncio
import re
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from pathlib import Path

import structlog
from pydantic import BaseModel

from zerknij.contracts.atlassian import (
    DEFAULT_TICKET_REGEX,
    BranchInfo,
    JiraSearch,
    quote_jql,
    ticket_from_branch,
)
from zerknij.core.clock import TZ, WEEKDAYS_SHORT_PL, Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.git import FIELD_SEP, GitError, fetch, pushes_log
from zerknij.core.preview import preview
from zerknij.modules.macros.config import WEEKDAY_INDEX, StandupConfig, Weekday
from zerknij.modules.macros.look import BUILTIN_LOOKS
from zerknij.modules.macros.model import MacroOutcome

log = structlog.get_logger(__name__)

STANDUP_ID = "standup"
STANDUP_LABEL = "Podsumowanie wczoraj"
TEXT_ITEM_CHARS = 60
SUBJECT_CHARS = 140
MAX_LOOKBACK_DAYS = 7
NO_JIRA_WARNING = "Jira: brak sekcji atlassian.jira w config.yaml"
EMPTY = "—"
REMOTE_PREFIX = "refs/remotes/"
ORIGIN_PREFIX = "origin/"


class StandupIssue(BaseModel):
    key: str
    summary: str
    url: str


class StandupCommit(BaseModel):
    sha: str
    subject: str
    at: datetime


class StandupPush(BaseModel):
    repo: str
    branch: str
    ticket: str | None
    commits: list[StandupCommit]


class StandupResult(BaseModel):
    since: datetime
    done: list[StandupIssue]
    in_progress: list[StandupIssue]
    pushes: list[StandupPush]
    warnings: list[str]
    text: str


def ticket_pattern(branch: BranchInfo | None) -> re.Pattern[str]:
    """`atlassian.branch.pattern` from `BranchInfo`; without the atlassian module its default."""
    return branch.pattern if branch is not None else re.compile(DEFAULT_TICKET_REGEX)


def standup_since(today: date, workdays: Sequence[Weekday]) -> datetime:
    """Midnight (`TZ`) of the last working day strictly before `today`, at most 7 days back."""
    indexes = {WEEKDAY_INDEX[day] for day in workdays}
    for back in range(1, MAX_LOOKBACK_DAYS + 1):
        day = today - timedelta(days=back)
        if day.weekday() in indexes:
            return datetime.combine(day, time(0, 0), tzinfo=TZ)
    raise ValueError("workdays: brak dnia roboczego w ostatnich 7 dniach")


def done_jql(from_status: str, to_status: str, since: datetime) -> str:
    return (
        f"status CHANGED FROM {quote_jql(from_status)} TO {quote_jql(to_status)} "
        f"AFTER {quote_jql(since.strftime('%Y/%m/%d %H:%M'))} "
        "AND (assignee = currentUser() OR assignee WAS currentUser()) ORDER BY updated DESC"
    )


def in_progress_jql(from_status: str) -> str:
    return f"assignee = currentUser() AND status = {quote_jql(from_status)}"


def _branch_of(source: str) -> str:
    """Branch from the `--source` source: without `refs/remotes/` and without the first
    `origin/`.
    """
    branch = source.removeprefix(REMOTE_PREFIX)
    return branch.removeprefix(ORIGIN_PREFIX)


def parse_pushes(raw: str, *, repo: str, ticket_regex: re.Pattern[str]) -> list[StandupPush]:
    """`pushes_log` rows grouped by branch; newer pushes first.

    A branch's commits stay in `git log` order (newest first). Rows with a different number of
    fields, an empty sha or source, or a date without a timezone or an unparsable one are skipped.
    """
    by_branch: dict[str, list[StandupCommit]] = {}
    for line in raw.splitlines():
        fields = line.split(FIELD_SEP)
        if len(fields) != 4:
            continue
        sha, source, subject, date_text = fields
        branch = _branch_of(source.strip())
        if not sha or not branch:
            continue
        try:
            at = datetime.fromisoformat(date_text.strip())
        except ValueError:
            continue
        if at.tzinfo is None:
            continue
        by_branch.setdefault(branch, []).append(
            StandupCommit(sha=sha, subject=preview(subject, SUBJECT_CHARS), at=at)
        )
    pushes = [
        StandupPush(
            repo=repo,
            branch=branch,
            ticket=ticket_from_branch(branch, ticket_regex),
            commits=commits,
        )
        for branch, commits in by_branch.items()
    ]
    pushes.sort(key=lambda push: max(commit.at for commit in push.commits), reverse=True)
    return pushes


def commits_label(n: int) -> str:
    if n == 1:
        return "commit"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "commity"
    return "commitów"


def _section(title: str, lines: Sequence[str]) -> list[str]:
    if not lines:
        return [f"{title}: {EMPTY}"]
    return [f"{title}:", *(f"• {line}" for line in lines)]


def standup_text(
    *,
    since: datetime,
    from_status: str,
    to_status: str,
    done: Sequence[StandupIssue],
    in_progress: Sequence[StandupIssue],
    pushes: Sequence[StandupPush],
    warnings: Sequence[str],
) -> str:
    def issue_line(item: StandupIssue) -> str:
        return f"{item.key} {preview(item.summary, TEXT_ITEM_CHARS)}"

    def push_line(push: StandupPush) -> str:
        last = preview(push.commits[0].subject, TEXT_ITEM_CHARS)
        count = len(push.commits)
        return f"{push.branch}: {count} {commits_label(count)} (ostatni: „{last}”)"

    since_label = f"{WEEKDAYS_SHORT_PL[since.weekday()]} {since:%d.%m}"
    lines = [f"Standup (od {since_label})"]
    lines += _section(f"Zrobione ({from_status} → {to_status})", [issue_line(i) for i in done])
    lines += _section(f"W toku ({from_status})", [issue_line(i) for i in in_progress])
    lines += _section("Pushe", [push_line(p) for p in pushes])
    lines.append(f"Blokery: {EMPTY}")
    if warnings:
        lines.append("Uwagi:")
        lines += [f"• {warning}" for warning in warnings]
    return "\n".join(lines)


class StandupMacro:
    id = STANDUP_ID
    label = STANDUP_LABEL
    icon: str | None = BUILTIN_LOOKS[STANDUP_ID][0]
    color: str | None = BUILTIN_LOOKS[STANDUP_ID][1]

    def __init__(
        self,
        config: StandupConfig,
        *,
        jira: JiraSearch | None,
        ticket_regex: re.Pattern[str],
        clock: Clock,
    ) -> None:
        self._config = config
        self._jira = jira
        self._ticket_regex = ticket_regex
        self._clock = clock

    async def run(self) -> MacroOutcome:
        since = standup_since(self._clock.now().astimezone(TZ).date(), self._config.workdays)
        warnings: list[str] = []
        done = await self._issues(
            done_jql(self._config.from_status, self._config.to_status, since), warnings
        )
        in_progress = await self._issues(in_progress_jql(self._config.from_status), warnings)
        pushes: list[StandupPush] = []
        for repo in self._config.repos:
            pushes += await self._repo_pushes(repo, since, warnings)
        pushes.sort(key=lambda push: max(commit.at for commit in push.commits), reverse=True)
        text = standup_text(
            since=since,
            from_status=self._config.from_status,
            to_status=self._config.to_status,
            done=done,
            in_progress=in_progress,
            pushes=pushes,
            warnings=warnings,
        )
        result = StandupResult(
            since=since,
            done=done,
            in_progress=in_progress,
            pushes=pushes,
            warnings=warnings,
            text=text,
        )
        log.info(
            "standup_done",
            done=len(done),
            in_progress=len(in_progress),
            pushes=len(pushes),
            commits=sum(len(push.commits) for push in pushes),
            warnings=len(warnings),
        )
        return MacroOutcome(ok=True, result=result.model_dump(mode="json"), error=None)

    def _warn(self, warnings: list[str], message: str) -> None:
        if message not in warnings:
            warnings.append(message)

    async def _issues(self, jql: str, warnings: list[str]) -> list[StandupIssue]:
        """Tickets from `jql`; a Jira error is a warning and an empty list (decision 4)."""
        if self._jira is None or not self._jira.available:
            self._warn(warnings, NO_JIRA_WARNING)
            return []
        try:
            issues = await self._jira.search(jql)
        except SourceFailure as exc:
            self._warn(warnings, exc.message)
            return []
        return [StandupIssue(key=item.key, summary=item.summary, url=item.url) for item in issues]

    async def _repo_pushes(
        self, repo: Path, since: datetime, warnings: list[str]
    ) -> list[StandupPush]:
        name = repo.name
        if not await asyncio.to_thread(repo.is_dir):
            warnings.append(f"git {name}: brak repozytorium")
            return []
        try:
            await fetch(repo)
        except GitError as exc:
            # Continue on local refs: pushes from before the last fetch are in the repo anyway.
            warnings.append(f"git fetch {name}: {exc}")
        try:
            raw = await pushes_log(
                repo,
                author_email=self._config.author_email,
                since=since,
                exclude=self._config.exclude_branches,
            )
        except GitError as exc:
            warnings.append(f"git log {name}: {exc}")
            return []
        return parse_pushes(raw, repo=name, ticket_regex=self._ticket_regex)
