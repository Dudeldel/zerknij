"""`fetch` and `pushes_log` on the real `git` in tmp_path (bare remote and clone, no network)."""

import asyncio
import os
import shutil
import stat
import subprocess
import time
from datetime import datetime
from pathlib import Path

import pytest

from zerknij.core import git
from zerknij.core.clock import TZ
from zerknij.core.git import FIELD_SEP, GitError, fetch, pushes_log
from zerknij.modules.atlassian.config import BranchConfig
from zerknij.modules.macros.config import DEFAULT_EXCLUDE_BRANCHES
from zerknij.modules.macros.standup import parse_pushes

pytestmark = pytest.mark.linux_only  # POSIX shell fakes and real git; the Windows guard forbids git

ME = "ja@example.invalid"
SINCE = datetime(2026, 10, 2, 0, 0, tzinfo=TZ)
BEFORE = "2026-10-01T12:00:00+02:00"
AFTER_1 = "2026-10-02T09:00:00+02:00"
AFTER_2 = "2026-10-02T11:00:00+02:00"


def run_git(repo: Path, *args: str, env: dict[str, str] | None = None) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        env={**os.environ, **(env or {})},
    )


def commit(repo: Path, message: str, when: str, *, author: str = ME) -> None:
    env = {
        "GIT_AUTHOR_DATE": when,
        "GIT_COMMITTER_DATE": when,
        "GIT_AUTHOR_NAME": "Autor",
        "GIT_AUTHOR_EMAIL": author,
        "GIT_COMMITTER_NAME": "Autor",
        "GIT_COMMITTER_EMAIL": author,
    }
    run_git(repo, "commit", "--allow-empty", "-m", message, env=env)


@pytest.fixture
def repos(tmp_path: Path) -> tuple[Path, Path]:
    """`(origin.git, work)`: everything pushed, then `fetch` in `work` still changes nothing."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    subprocess.run(
        ["git", "init", "--bare", "-b", "master", str(origin)], check=True, capture_output=True
    )
    work.mkdir()
    run_git(work, "init", "-b", "master")
    run_git(work, "remote", "add", "origin", str(origin))
    commit(work, "Start", BEFORE)
    run_git(work, "checkout", "-b", "DEMO-1-opis")
    commit(work, "DEMO-1: stary", BEFORE)
    commit(work, "DEMO-1: pierwszy", AFTER_1)
    commit(work, "DEMO-1: drugi", AFTER_2)
    # An address containing mine as a fragment: `--author=<…>` with angle brackets misses it.
    commit(work, "DEMO-1: cudzy", AFTER_2, author=f"x{ME}")
    run_git(work, "checkout", "master")
    commit(work, "Na master", AFTER_1)
    commit(work, "Cudzy", AFTER_1, author="inny@example.invalid")
    run_git(work, "checkout", "-b", "DEMO-2-merge")
    commit(work, "DEMO-2: zmiana", BEFORE)
    run_git(work, "checkout", "master")
    run_git(
        work,
        "merge",
        "--no-ff",
        "-m",
        "Merge DEMO-2",
        "DEMO-2-merge",
        env={
            "GIT_AUTHOR_DATE": AFTER_1,
            "GIT_COMMITTER_DATE": AFTER_1,
            "GIT_AUTHOR_NAME": "Autor",
            "GIT_AUTHOR_EMAIL": ME,
            "GIT_COMMITTER_NAME": "Autor",
            "GIT_COMMITTER_EMAIL": ME,
        },
    )
    run_git(work, "push", "origin", "--all")
    return origin, work


async def test_pushes_log_only_my_new_non_excluded_commits(repos: tuple[Path, Path]) -> None:
    _, work = repos
    await fetch(work)
    raw = await pushes_log(work, author_email=ME, since=SINCE, exclude=DEFAULT_EXCLUDE_BRANCHES)
    pushes = parse_pushes(raw, repo="work", ticket_regex=BranchConfig().pattern)
    assert len(pushes) == 1
    push = pushes[0]
    assert (push.repo, push.branch, push.ticket) == ("work", "DEMO-1-opis", "DEMO-1")
    assert [commit.subject for commit in push.commits] == ["DEMO-1: drugi", "DEMO-1: pierwszy"]


async def test_pushes_log_without_exclude_includes_master(repos: tuple[Path, Path]) -> None:
    _, work = repos
    raw = await pushes_log(work, author_email=ME, since=SINCE, exclude=[])
    branches = {line.split(FIELD_SEP)[1] for line in raw.splitlines()}
    assert branches == {"origin/DEMO-1-opis", "origin/master"}


async def test_fetch_passes_no_prompt_environment(
    repos: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, work = repos
    monkeypatch.setenv("PARENT_MARK", "z-rodzica")
    dump = tmp_path / "env.txt"
    real = shutil.which("git")
    wrapper = tmp_path / "git-wrapper"
    wrapper.write_text(
        "#!/bin/sh\n"
        f'case "$*" in *fetch*) echo "$GIT_TERMINAL_PROMPT $SSH_ASKPASS_REQUIRE $PARENT_MARK" > {dump};; esac\n'
        f'exec {real} "$@"\n'
    )
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(git, "GIT", str(wrapper))
    await fetch(work)
    assert dump.read_text(encoding="utf-8").strip() == "0 never z-rodzica"


async def test_fetch_with_missing_origin_is_git_error(repos: tuple[Path, Path]) -> None:
    origin, work = repos
    shutil.rmtree(origin)
    with pytest.raises(GitError) as info:
        await fetch(work)
    assert str(info.value).startswith("git: kod wyjścia ")
    # Local refs still readable.
    raw = await pushes_log(work, author_email=ME, since=SINCE, exclude=DEFAULT_EXCLUDE_BRANCHES)
    assert "DEMO-1: drugi" in raw


def sleeping_child_git(tmp_path: Path) -> tuple[Path, Path]:
    """Fake `git`: a background `sleep` child, its pid in a file; it waits for the child itself."""
    pid_file = tmp_path / "child-pid"
    fake = tmp_path / "fake-git"
    fake.write_text(f"#!/bin/sh\nsleep 30 &\necho $! > {pid_file}\nwait\n")
    fake.chmod(0o755)
    return fake, pid_file


async def assert_gone(pid: int) -> None:
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        await asyncio.sleep(0.05)
    pytest.fail("potomek git nadal żyje")


async def test_fetch_timeout_kills_the_whole_process_group(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake, pid_file = sleeping_child_git(tmp_path)
    monkeypatch.setattr(git, "GIT", str(fake))
    monkeypatch.setattr(git, "FETCH_TIMEOUT_S", 0.3)
    started = time.monotonic()
    with pytest.raises(GitError) as info:
        await fetch(tmp_path)
    # Without killing the group `wait()` would wait for the child (30 s) that holds the pipes.
    assert time.monotonic() - started < 5
    assert "brak odpowiedzi" in str(info.value)
    await assert_gone(int(pid_file.read_text(encoding="utf-8")))


async def test_cancelled_fetch_kills_the_whole_process_group(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake, pid_file = sleeping_child_git(tmp_path)
    monkeypatch.setattr(git, "GIT", str(fake))
    task = asyncio.create_task(fetch(tmp_path))
    for _ in range(100):
        if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip():
            break
        await asyncio.sleep(0.02)
    started = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - started < 5
    await assert_gone(int(pid_file.read_text(encoding="utf-8")))
