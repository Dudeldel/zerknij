"""`git` with a timeout (spec §11: subprocesses have their own timeouts).

No shell, stdin on /dev/null. `GitError` messages go to action responses, so they contain only
constants and the exit code; stderr (may carry paths and addresses) goes only to the log.
"""

import asyncio
import os
import signal
import subprocess
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path

import structlog

log = structlog.get_logger(__name__)

GIT = "git"  # a module constant, so tests can substitute a stub
GIT_TIMEOUT_S = 5.0
FETCH_TIMEOUT_S = 20.0
LOG_TIMEOUT_S = 10.0
# A fetch from the service has no terminal: with a key without an agent `git` must fail, not ask.
FETCH_ENV: dict[str, str] = {"GIT_TERMINAL_PROMPT": "0", "SSH_ASKPASS_REQUIRE": "never"}
FIELD_SEP = "\x1f"


class GitError(Exception):
    """Could not read the repository state; the message is built from constants."""


class GitExitError(GitError):
    """`git` exited with a non-zero code (the program works, it refused the command)."""


def _kill_group(process: asyncio.subprocess.Process) -> None:
    """SIGKILL for the whole process group (`start_new_session`: pgid equal to pid)."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass  # the group no longer exists (the process exited on its own)


async def _git(
    repo: Path,
    *args: str,
    timeout_s: float | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Limit defaults to `GIT_TIMEOUT_S` (read at call time); `env` is added to `os.environ`."""
    if timeout_s is None:
        timeout_s = GIT_TIMEOUT_S
    try:
        process = await asyncio.create_subprocess_exec(
            GIT,
            "-C",
            str(repo),
            *args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            # Own session: without a controlling terminal `ssh` does not ask for a password via
            # /dev/tty, and on timeout or cancellation the whole group (with `git` descendants) can
            # be killed.
            start_new_session=True,
            env=None if env is None else {**os.environ, **env},
        )
    except OSError as exc:
        log.warning("git_spawn_failed", error=f"{type(exc).__name__}: {exc}")
        raise GitError("git: brak programu git") from exc
    try:
        async with asyncio.timeout(timeout_s):
            stdout, stderr = await process.communicate()
    except TimeoutError as exc:
        # `communicate` interrupted by a timeout leaves the process alive: kill and reap.
        _kill_group(process)
        await process.wait()
        raise GitError(f"git: brak odpowiedzi w {timeout_s:g} s") from exc
    except BaseException:  # action cancellation (action limit, daemon stop)
        _kill_group(process)
        await process.wait()
        raise
    if process.returncode != 0:
        log.warning(
            "git_failed",
            args=list(args),
            code=process.returncode,
            stderr=stderr.decode(errors="replace")[:500],
        )
        raise GitExitError(f"git: kod wyjścia {process.returncode}")
    return stdout.decode(errors="replace").rstrip()


async def current_branch(repo: Path) -> str:
    """Name of the current branch; an empty string on a detached HEAD."""
    return await _git(repo, "branch", "--show-current")


async def remote_url(repo: Path, remote: str = "origin") -> str:
    return await _git(repo, "remote", "get-url", remote)


async def fetch(repo: Path) -> None:
    """`git fetch --prune --quiet` without a password prompt; an error is `GitError` (stderr only in
    the log).
    """
    await _git(repo, "fetch", "--prune", "--quiet", timeout_s=FETCH_TIMEOUT_S, env=FETCH_ENV)


async def pushes_log(
    repo: Path, *, author_email: str, since: datetime, exclude: Sequence[str]
) -> str:
    """Author's commits since `since` from all remote branches (without `exclude` patterns).

    Rows `sha<FIELD_SEP>source<FIELD_SEP>subject<FIELD_SEP>date`; `%S` is needed because with a
    custom format `--source` prints the branch only through it.
    """
    return await _git(
        repo,
        "log",
        "--source",
        *(f"--exclude={pattern}" for pattern in exclude),
        "--remotes",
        "--no-merges",
        f"--author=<{author_email}>",
        f"--since={since.isoformat()}",
        "--format=%H%x1f%S%x1f%s%x1f%aI",
        timeout_s=LOG_TIMEOUT_S,
    )


async def is_repo(repo: Path) -> bool:
    """Whether `repo` is inside a git repository (`git rev-parse --git-dir`).

    A refusal by `git` (e.g. a missing directory or a directory outside a repo) is `False`; a
    missing program and no response remain `GitError`.
    """
    try:
        await _git(repo, "rev-parse", "--git-dir")
    except GitExitError:
        return False
    return True


async def remote_refs(repo: Path) -> list[str]:
    """Remote branches like `origin/master` (without `refs/remotes/`), in `for-each-ref` order."""
    output = await _git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes")
    prefix = "refs/remotes/"
    return [line.removeprefix(prefix) for line in output.splitlines() if line.startswith(prefix)]
