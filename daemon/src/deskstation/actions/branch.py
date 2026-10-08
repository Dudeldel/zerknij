"""Ticket i remote z repozytorium `dev_repo` (spec §9, §10.3).

Nazwa gałęzi to dana z zewnątrz, a klucz ticketu trafia do ścieżek URL-i (`/browse/{key}`,
`/issue/{key}/transitions`), więc każdy klucz przechodzi przez `TICKET_KEY_PATTERN`.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from deskstation.core.actions import ActionError
from deskstation.integrations.git import GitError, current_branch, remote_url

# `[0-9]`, nie `\d`: `\d` pasuje do cyfr Unicode (np. arabsko-indyjskich), a klucz trafia do URL-a.
TICKET_KEY_PATTERN = r"^[A-Z][A-Z0-9_]+-[0-9]+$"
_TICKET_KEY = re.compile(TICKET_KEY_PATTERN)
_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
# scp (`git@bitbucket.org:ws/repo.git`) i URL-e (`https://u@bitbucket.org/ws/repo`), host dokładnie
# `bitbucket.org`; ws i repo sprawdza `_SLUG`.
_BITBUCKET_REMOTE = re.compile(
    r"^(?:[A-Za-z][A-Za-z0-9+.-]*://)?(?:[^@/\s]+@)?bitbucket\.org[:/]([^/]+)/(.+?)(?:\.git)?$"
)

NO_DEV_REPO = "Brak dev_repo w config.yaml"
DETACHED_HEAD = "dev_repo nie jest na żadnej gałęzi"


@dataclass(frozen=True)
class BitbucketRemote:
    workspace: str
    repo: str


def ticket_from_branch(branch: str, regex: re.Pattern[str]) -> str | None:
    """Klucz ticketu z grupy 1; wynik niepasujący do `TICKET_KEY_PATTERN` to `None`."""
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
