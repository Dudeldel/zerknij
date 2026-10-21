"""`doctor`: the `dev_repo` check (spec §4.4, §9)."""

import subprocess
from pathlib import Path

import pytest

from zerknij.core.checks import Check
from zerknij.modules.atlassian.checks import check_dev_repo
from zerknij.modules.atlassian.config import AtlassianSection, BitbucketConfig

BITBUCKET = BitbucketConfig(workspace="demo-ws", repos=["alpha"])


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def make_repo(tmp_path: Path, branch: str, origin: str | None = None) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", branch)
    if origin is not None:
        git(repo, "remote", "add", "origin", origin)
    return repo


async def test_without_dev_repo_is_ok_and_says_what_is_unavailable() -> None:
    assert await check_dev_repo(AtlassianSection()) == Check(
        "dev_repo",
        True,
        'brak atlassian.dev_repo w config.yaml (akcje branch.* i "@branch" niedostępne)',
    )


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_repo_with_ticket_and_bitbucket_origin(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "DEMO-101-opis", "git@bitbucket.org:demo-ws/alpha.git")
    assert await check_dev_repo(AtlassianSection(dev_repo=repo, bitbucket=BITBUCKET)) == Check(
        "dev_repo", True, "gałąź DEMO-101-opis, ticket DEMO-101, origin: demo-ws/alpha"
    )


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_branch_without_ticket_says_brak(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "main", "https://bitbucket.org/demo-ws/beta")
    assert await check_dev_repo(AtlassianSection(dev_repo=repo)) == Check(
        "dev_repo", True, "gałąź main, ticket brak, origin: demo-ws/beta"
    )


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_directory_without_repo_fails(tmp_path: Path) -> None:
    check = await check_dev_repo(AtlassianSection(dev_repo=tmp_path))
    assert check.name == "dev_repo"
    assert not check.ok
    assert check.detail.startswith("git: ")
    assert str(tmp_path) not in check.detail


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_missing_directory_fails(tmp_path: Path) -> None:
    check = await check_dev_repo(AtlassianSection(dev_repo=tmp_path / "nie-ma"))
    assert not check.ok


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_non_bitbucket_origin_is_ok_without_bitbucket_section(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "main", "git@github.com:demo-ws/alpha.git")
    assert await check_dev_repo(AtlassianSection(dev_repo=repo)) == Check(
        "dev_repo", True, "gałąź main, ticket brak, origin poza Bitbucketem"
    )


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_repo_without_origin_is_ok_without_bitbucket_section(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "DEMO-5-x")
    assert await check_dev_repo(AtlassianSection(dev_repo=repo)) == Check(
        "dev_repo", True, "gałąź DEMO-5-x, ticket DEMO-5, origin poza Bitbucketem"
    )


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_github_origin_fails_when_bitbucket_is_configured(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "main", "git@github.com:demo-ws/alpha.git")
    check = await check_dev_repo(AtlassianSection(dev_repo=repo, bitbucket=BITBUCKET))
    assert not check.ok
    assert check.detail.startswith("gałąź main, ticket brak, origin poza Bitbucketem")
    assert "branch.open_pr" in check.detail


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_missing_origin_fails_when_bitbucket_is_configured(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "main")
    check = await check_dev_repo(AtlassianSection(dev_repo=repo, bitbucket=BITBUCKET))
    assert not check.ok
    assert "branch.open_pr" in check.detail


@pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git
async def test_detached_head_is_described(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, "main", "git@bitbucket.org:demo-ws/alpha.git")
    git(
        repo,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "--allow-empty",
        "-m",
        "x",
    )
    git(repo, "checkout", "--detach")
    assert await check_dev_repo(AtlassianSection(dev_repo=repo)) == Check(
        "dev_repo", True, "odłączony HEAD, ticket brak, origin: demo-ws/alpha"
    )
