"""Ticket and remote from `dev_repo`: the branch is external data, the key ends up in URL paths."""

import re
import subprocess
from pathlib import Path

import pytest

from zerknij.api.server import HTTP_STATUS_BY_ERROR
from zerknij.contracts.atlassian import TICKET_KEY_PATTERN, ticket_from_branch
from zerknij.core.actions import ActionError
from zerknij.modules.atlassian.branch import (
    BitbucketRemote,
    branch_ticket,
    dev_branch,
    dev_remote,
    parse_bitbucket_remote,
)

DEFAULT_REGEX = re.compile(r"^([A-Z][A-Z0-9]+-\d+)")
IDENTITY = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]


def run_git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def make_repo(tmp_path: Path, branch: str) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    run_git(repo, "init", "-b", branch)
    return repo


@pytest.mark.parametrize(
    ("branch", "expected"),
    [
        ("DEMO-101-opis", "DEMO-101"),
        ("DEMO-101", "DEMO-101"),
        ("feature/DEMO-101", None),
        ("main", None),
        ("", None),
    ],
)
def test_ticket_from_branch_default_regex(branch: str, expected: str | None) -> None:
    assert ticket_from_branch(branch, DEFAULT_REGEX) == expected


@pytest.mark.parametrize("branch", ["DEMO-1/../x--a", "DEMO-1?x=1--a", "demo-1--a", "DEMO-٣--a"])
def test_ticket_from_branch_rejects_unsafe_key_from_custom_regex(branch: str) -> None:
    assert ticket_from_branch(branch, re.compile(r"^(.+?)--")) is None


def test_ticket_key_pattern() -> None:
    assert re.fullmatch(TICKET_KEY_PATTERN, "DEMO-101")
    assert re.fullmatch(TICKET_KEY_PATTERN, "AB_C-1")
    assert not re.fullmatch(TICKET_KEY_PATTERN, "DEMO-1\n")
    assert not re.fullmatch(TICKET_KEY_PATTERN, "demo-1")
    assert not re.fullmatch(TICKET_KEY_PATTERN, "DEMO-٣")  # Arabic-Indic digit


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_branch_ticket_from_repo(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "DEMO-101-opis")
    assert await branch_ticket(repo, DEFAULT_REGEX) == "DEMO-101"
    assert await dev_branch(repo) == "DEMO-101-opis"


# Git rejects `?` and `..` in branch names, so on a real repo only the names git accepts will do.
@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
@pytest.mark.parametrize("branch", ["demo-1--a", "DEMO-1&x=1--a", "DEMO-1#frag--a"])
async def test_branch_ticket_unsafe_branch(tmp_path: Path, branch: str) -> None:
    repo = make_repo(tmp_path, branch)
    with pytest.raises(ActionError) as info:
        await branch_ticket(repo, re.compile(r"^(.+?)--"))
    assert info.value.code == "no_ticket_in_branch"


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_branch_without_key(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "main")
    with pytest.raises(ActionError) as info:
        await branch_ticket(repo, DEFAULT_REGEX)
    assert info.value.code == "no_ticket_in_branch"
    assert info.value.message == "Gałąź main nie zawiera klucza ticketu"


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_detached_head(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "DEMO-101")
    run_git(repo, *IDENTITY, "commit", "--allow-empty", "-m", "x")
    run_git(repo, "checkout", "--detach")
    with pytest.raises(ActionError) as ticket:
        await branch_ticket(repo, DEFAULT_REGEX)
    assert (ticket.value.code, ticket.value.message) == (
        "no_ticket_in_branch",
        "dev_repo nie jest na żadnej gałęzi",
    )
    with pytest.raises(ActionError) as branch:
        await dev_branch(repo)
    assert (branch.value.code, branch.value.message) == (
        "unavailable",
        "dev_repo nie jest na żadnej gałęzi",
    )


async def test_missing_dev_repo() -> None:
    for call in (
        dev_branch(None),
        branch_ticket(None, DEFAULT_REGEX),
        dev_remote(None),
    ):
        with pytest.raises(ActionError) as info:
            await call
        assert (info.value.code, info.value.message) == (
            "unavailable",
            "Brak atlassian.dev_repo w config.yaml",
        )


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_nonexistent_dir_is_failed(tmp_path: Path) -> None:
    missing = tmp_path / "nie-ma"
    for call in (
        dev_branch(missing),
        branch_ticket(missing, DEFAULT_REGEX),
        dev_remote(missing),
    ):
        with pytest.raises(ActionError) as info:
            await call
        assert (info.value.code, info.value.message) == ("failed", "git: kod wyjścia 128")


@pytest.mark.parametrize(
    "url",
    [
        "git@bitbucket.org:demo-ws/alpha.git",
        "https://ktos@bitbucket.org/demo-ws/alpha.git",
        "https://bitbucket.org/demo-ws/alpha",
        "ssh://git@bitbucket.org/demo-ws/alpha.git",
    ],
)
def test_parse_bitbucket_remote(url: str) -> None:
    assert parse_bitbucket_remote(url) == BitbucketRemote("demo-ws", "alpha")


@pytest.mark.parametrize(
    "url",
    [
        "git@github.com:demo-ws/alpha.git",
        "https://bitbucket.org/demo-ws/al pha.git",
        "https://evil.example/bitbucket.org/demo-ws/alpha.git/extra",
        "https://bitbucket.org/demo-ws/alpha/extra",
        "https://notbitbucket.org/demo-ws/alpha.git",
        "https://bitbucket.org.evil.example/demo-ws/alpha.git",
    ],
)
def test_parse_bitbucket_remote_rejects(url: str) -> None:
    assert parse_bitbucket_remote(url) is None


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_dev_remote(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "main")
    run_git(repo, "remote", "add", "origin", "git@bitbucket.org:demo-ws/alpha.git")
    assert await dev_remote(repo) == BitbucketRemote("demo-ws", "alpha")


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_dev_remote_outside_bitbucket(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "main")
    run_git(repo, "remote", "add", "origin", "git@github.com:demo-ws/alpha.git")
    with pytest.raises(ActionError) as info:
        await dev_remote(repo)
    assert (info.value.code, info.value.message) == (
        "unavailable",
        "Remote origin w dev_repo nie wskazuje na Bitbucket",
    )


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_dev_remote_without_origin(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "main")
    with pytest.raises(ActionError) as info:
        await dev_remote(repo)
    assert info.value.code == "failed"


def test_no_ticket_in_branch_maps_to_404() -> None:
    assert HTTP_STATUS_BY_ERROR["no_ticket_in_branch"] == 404
