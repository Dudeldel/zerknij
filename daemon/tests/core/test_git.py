"""`git` with a timeout: repos created in tmp_path, a fake program for the timeout."""

import os
import subprocess
from pathlib import Path

import pytest

from zerknij.core import git
from zerknij.core.git import GitError, current_branch, remote_url

pytestmark = pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git

IDENTITY = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]


def run_git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    run_git(path, "init", "-b", "DEMO-101-opis")
    return path


async def test_current_branch(repo: Path) -> None:
    assert await current_branch(repo) == "DEMO-101-opis"


async def test_detached_head_is_empty(repo: Path) -> None:
    run_git(repo, *IDENTITY, "commit", "--allow-empty", "-m", "x")
    run_git(repo, "checkout", "--detach")
    assert await current_branch(repo) == ""


async def test_remote_url(repo: Path) -> None:
    run_git(repo, "remote", "add", "origin", "git@bitbucket.org:demo-ws/alpha.git")
    assert await remote_url(repo) == "git@bitbucket.org:demo-ws/alpha.git"


async def test_missing_remote_is_git_error(repo: Path) -> None:
    with pytest.raises(GitError) as info:
        await remote_url(repo)
    assert str(info.value).startswith("git: kod wyjścia ")


async def test_not_a_repo_is_exit_128(tmp_path: Path) -> None:
    with pytest.raises(GitError) as info:
        await current_branch(tmp_path)
    assert str(info.value) == "git: kod wyjścia 128"


async def test_stderr_is_not_in_message(tmp_path: Path) -> None:
    missing = tmp_path / "SEKRET-katalog"
    with pytest.raises(GitError) as info:
        await current_branch(missing)
    assert "SEKRET" not in str(info.value)


async def test_missing_program(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(git, "GIT", str(tmp_path / "nie-ma-takiego-git"))
    with pytest.raises(GitError) as info:
        await current_branch(tmp_path)
    assert str(info.value) == "git: brak programu git"


async def test_timeout_kills_process(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    fake = tmp_path / "fake-git"
    fake.write_text(f"#!/bin/sh\necho $$ > {pid_file}\nexec sleep 30\n")
    fake.chmod(0o755)
    monkeypatch.setattr(git, "GIT", str(fake))
    monkeypatch.setattr(git, "GIT_TIMEOUT_S", 0.3)
    with pytest.raises(GitError) as info:
        await current_branch(tmp_path)
    assert "brak odpowiedzi" in str(info.value)
    pid = int(pid_file.read_text(encoding="utf-8"))
    # Process killed and reaped: kill(pid, 0) must no longer find it (not a zombie).
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
