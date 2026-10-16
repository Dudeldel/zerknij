"""Ticket and remote from the `dev_repo` repository (spec §9, §10.3).

The branch name is external data, and the ticket key ends up in URL paths (`/browse/{key}`,
`/issue/{key}/transitions`), so every key goes through `TICKET_KEY_PATTERN`.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from zerknij.contracts.atlassian import BranchInfo
from zerknij.core.actions import ActionError
from zerknij.core.git import GitError, current_branch, remote_url

# `[0-9]`, not `\d`: `\d` matches Unicode digits (e.g. Arabic-Indic ones), and the key ends up in a
# URL.
TICKET_KEY_PATTERN = r"^[A-Z][A-Z0-9_]+-[0-9]+$"
_TICKET_KEY = re.compile(TICKET_KEY_PATTERN)
_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
# scp (`git@bitbucket.org:ws/repo.git`) and URLs (`https://u@bitbucket.org/ws/repo`), host exactly
# `bitbucket.org`; ws and repo are checked by `_SLUG`.
_BITBUCKET_REMOTE = re.compile(
    r"^(?:[A-Za-z][A-Za-z0-9+.-]*://)?(?:[^@/\s]+@)?bitbucket\.org[:/]([^/]+)/(.+?)(?:\.git)?$"
)

NO_DEV_REPO = "Brak atlassian.dev_repo w config.yaml"
DETACHED_HEAD = "dev_repo nie jest na żadnej gałęzi"


@dataclass(frozen=True)
class BitbucketRemote:
    workspace: str
    repo: str


def ticket_from_branch(branch: str, regex: re.Pattern[str]) -> str | None:
    """Ticket key from group 1; a result not matching `TICKET_KEY_PATTERN` is `None`."""
    match = regex.search(branch)
    if match is None:
        return None
    key = match.group(1)
    if key is None or _TICKET_KEY.fullmatch(key) is None:
        return None
    return key


def _require_repo(dev_repo: Path | None) -> Path:
    if dev_repo is None:
        raise ActionError("unavailable", NO_DEV_REPO)
    return dev_repo


async def dev_branch(dev_repo: Path | None) -> str:
    repo = _require_repo(dev_repo)
    try:
        branch = await current_branch(repo)
    except GitError as exc:
        raise ActionError("failed", str(exc)) from exc
    if not branch:
        raise ActionError("unavailable", DETACHED_HEAD)
    return branch


async def branch_ticket(dev_repo: Path | None, regex: re.Pattern[str]) -> str:
    repo = _require_repo(dev_repo)
    try:
        branch = await current_branch(repo)
    except GitError as exc:
        raise ActionError("failed", str(exc)) from exc
    if not branch:
        raise ActionError("no_ticket_in_branch", DETACHED_HEAD)
    key = ticket_from_branch(branch, regex)
    if key is None:
        raise ActionError("no_ticket_in_branch", f"Gałąź {branch} nie zawiera klucza ticketu")
    return key


def parse_bitbucket_remote(url: str) -> BitbucketRemote | None:
    match = _BITBUCKET_REMOTE.match(url.strip())
    if match is None:
        return None
    workspace, repo = match.groups()
    if _SLUG.match(workspace) is None or _SLUG.match(repo) is None:
        return None
    return BitbucketRemote(workspace, repo)


async def dev_remote(dev_repo: Path | None) -> BitbucketRemote:
    repo = _require_repo(dev_repo)
    try:
        url = await remote_url(repo)
    except GitError as exc:
        raise ActionError("failed", str(exc)) from exc
    remote = parse_bitbucket_remote(url)
    if remote is None:
        raise ActionError("unavailable", "Remote origin w dev_repo nie wskazuje na Bitbucket")
    return remote


class BranchInfoService:
    """`BranchInfo` for other modules: `atlassian.branch.pattern` and the `branch.*` actions
    this module registered.
    """

    def __init__(self, pattern: re.Pattern[str], actions: frozenset[str]) -> None:
        self.pattern = pattern
        self._actions = actions

    def ticket_from_branch(self, branch: str) -> str | None:
        return ticket_from_branch(branch, self.pattern)

    def branch_actions(self) -> frozenset[str]:
        return self._actions


if TYPE_CHECKING:
    # Enforced by `mypy src`: the service must satisfy the shared contract.
    def _conforms(service: BranchInfoService) -> None:
        _info: BranchInfo = service
