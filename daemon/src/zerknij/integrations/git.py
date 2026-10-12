"""`git` z limitem czasu (spec §11: podprocesy mają własne timeouty).

Bez powłoki, stdin na /dev/null. Komunikaty `GitError` trafiają do odpowiedzi akcji, więc
zawierają tylko stałe i kod wyjścia; stderr (może nieść ścieżki i adresy) idzie wyłącznie do logu.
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

GIT = "git"  # stała modułu, żeby testy mogły podstawić atrapę
GIT_TIMEOUT_S = 5.0
FETCH_TIMEOUT_S = 20.0
LOG_TIMEOUT_S = 10.0
# Fetch z usługi nie ma terminala: przy kluczu bez agenta `git` ma się skończyć błędem, a nie pytać.
FETCH_ENV: dict[str, str] = {"GIT_TERMINAL_PROMPT": "0", "SSH_ASKPASS_REQUIRE": "never"}
FIELD_SEP = "\x1f"


class GitError(Exception):
    """Nie udało się odczytać stanu repozytorium; komunikat zbudowany ze stałych."""


class GitExitError(GitError):
    """`git` zakończył się kodem różnym od 0 (program działa, odmówił polecenia)."""


def _kill_group(process: asyncio.subprocess.Process) -> None:
    """SIGKILL dla całej grupy procesu (`start_new_session`: pgid równy pid)."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass  # grupa już nie istnieje (proces zakończył się sam)


async def _git(
    repo: Path,
    *args: str,
    timeout_s: float | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Limit domyślnie `GIT_TIMEOUT_S` (czytany przy wywołaniu); `env` dopisane do `os.environ`."""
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
            # Własna sesja: bez terminala sterującego `ssh` nie pyta o hasło przez /dev/tty, a przy
            # limicie albo anulowaniu da się zabić całą grupę (z potomkami `git`).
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
        # `communicate` przerwane przez timeout zostawia proces żywy: zabić i zebrać.
        _kill_group(process)
        await process.wait()
        raise GitError(f"git: brak odpowiedzi w {timeout_s:g} s") from exc
    except BaseException:  # anulowanie akcji (limit akcji, zatrzymanie daemona)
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
    """Nazwa bieżącej gałęzi; pusty napis przy odłączonym HEAD."""
    return await _git(repo, "branch", "--show-current")


async def remote_url(repo: Path, remote: str = "origin") -> str:
    return await _git(repo, "remote", "get-url", remote)


async def fetch(repo: Path) -> None:
    """`git fetch --prune --quiet` bez pytania o hasło; błąd to `GitError` (stderr tylko w logu)."""
    await _git(repo, "fetch", "--prune", "--quiet", timeout_s=FETCH_TIMEOUT_S, env=FETCH_ENV)


async def pushes_log(
    repo: Path, *, author_email: str, since: datetime, exclude: Sequence[str]
) -> str:
    """Commity autora od `since` ze wszystkich zdalnych gałęzi (bez wzorców `exclude`).

    Wiersze `sha<FIELD_SEP>źródło<FIELD_SEP>temat<FIELD_SEP>data`; `%S` jest potrzebne, bo przy
    własnym formacie `--source` wypisuje gałąź tylko przez nie.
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
    """Czy `repo` jest w repozytorium git (`git rev-parse --git-dir`).

    Odmowa `git` (np. brak katalogu albo katalog spoza repo) to `False`; brak programu i brak
    odpowiedzi to dalej `GitError`.
    """
    try:
        await _git(repo, "rev-parse", "--git-dir")
    except GitExitError:
        return False
    return True


async def remote_refs(repo: Path) -> list[str]:
    """Gałęzie zdalne jak `origin/master` (bez `refs/remotes/`), w kolejności `for-each-ref`."""
    output = await _git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes")
    prefix = "refs/remotes/"
    return [line.removeprefix(prefix) for line in output.splitlines() if line.startswith(prefix)]
