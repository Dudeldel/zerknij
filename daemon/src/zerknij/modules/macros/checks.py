"""`doctor` lines of the macros module (M7, spec §4.4, §13): each config macro, the favorite
macros and `standup`.

The result goes only to the user's terminal. `doctor` runs nothing apart from read-only commands
(`systemctl --user show-environment`, `bash -lc 'command -v …'`, `pgrep`, `pactl get-*`, `git
rev-parse` and `for-each-ref`) and does no `git fetch`.
"""

import os
import re
from collections.abc import Collection, Sequence
from fnmatch import fnmatchcase
from functools import partial
from pathlib import Path

from zerknij.contracts.atlassian import BranchInfo, JiraSearch, ticket_from_branch
from zerknij.core import git
from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.git import GitError
from zerknij.core.modules import DoctorCheck
from zerknij.modules.macros.config import (
    BUILTIN_MACRO_IDS,
    STEP_KINDS,
    LaunchStep,
    MacroConfig,
    MacrosSection,
    StandupConfig,
    TerminalStep,
)
from zerknij.modules.macros.look import FAVORITES_MAX
from zerknij.modules.macros.standup import ticket_pattern
from zerknij.platform import Capability
from zerknij.platform.launcher import AppLauncher, ProcessCheckError
from zerknij.platform.terminal import Terminal

UNKNOWN_SERVICE_PATH = (
    "PATH usługi nieznany (systemctl --user show-environment), sprawdzono PATH terminala"
)
# The kernel truncates the process name to this many characters.
_COMM_MAX = 15
# The shortest `basename(argv[0])` that matches as a substring of the process name.
_MIN_SUBSTRING = 4
# Interpreters and programs that launch other programs: their name does not say which application it
# is.
_GENERIC_PROGRAMS = frozenset(
    {
        "bash",
        "sh",
        "dash",
        "zsh",
        "env",
        "snap",
        "flatpak",
        "python",
        "python3",
        "node",
        "powershell",
        "pwsh",
        "cmd",
    }
)
BRANCH_EXAMPLES = 10
NO_LAUNCHER = f"Brak {Capability.AppLauncher} na tej platformie"
NO_TERMINAL = f"Brak {Capability.Terminal} na tej platformie"


def _candidates(name: str, argv0: str, names: set[str]) -> list[str]:
    """Running processes that may be the application of a step (spec §10.2), case-insensitive.

    A candidate has a name equal to `name` or to `basename(argv[0])` without a `.exe` suffix
    (truncated to 15 characters as in the kernel), or contains the latter when it has at least
    `_MIN_SUBSTRING` characters. `name` alone does not match as a substring: short names like `cli`
    would match `gsd-clipboard`. When `argv[0]` is an interpreter or a launcher (`bash`, `env`,
    `snap`, `powershell`…), only `name` counts.
    """
    program = Path(argv0).name.lower().removesuffix(".exe")[:_COMM_MAX]
    if program in _GENERIC_PROGRAMS:
        program = ""
    exact = {name.lower(), program} - {""}
    found = []
    for process in names:
        lowered = process.lower()
        if lowered in exact or (len(program) >= _MIN_SUBSTRING and program in lowered):
            found.append(process)
    return sorted(found)


class _Report:
    def __init__(self, launcher: AppLauncher | None = None) -> None:
        self._launcher = launcher
        self.problems: list[str] = []
        self.notes: list[str] = []
        # Notes are always shown, also next to problems.
        self.caveats: list[str] = []
        self._programs: dict[str, str | None] = {}
        self._names: set[str] | None = None
        self._path: str | None = None

    def problem(self, text: str) -> None:
        if text not in self.problems:
            self.problems.append(text)

    async def _login_path(self, launcher: AppLauncher) -> str:
        if self._path is None:
            path = await launcher.service_path()
            if path is None:
                self.caveats.append(UNKNOWN_SERVICE_PATH)
                path = os.environ.get("PATH", os.defpath)
            self._path = path
        return self._path

    async def program(self, program: str) -> None:
        if self._launcher is None:
            self.problem(NO_LAUNCHER)
            return
        if program not in self._programs:
            path = await self._login_path(self._launcher)
            self._programs[program] = await self._launcher.program_problem(program, path)
        problem = self._programs[program]
        if problem is not None:
            self.problem(problem)

    def process_names(self) -> set[str]:
        if self._names is None:
            assert self._launcher is not None  # checked by the caller
            try:
                self._names = self._launcher.process_names()
            except OSError:
                self._names = set()
        return self._names

    async def skip_if_running(self, step: LaunchStep) -> None:
        name = step.skip_if_running
        assert name is not None
        if self._launcher is None:
            self.problem(NO_LAUNCHER)
            return
        try:
            running = await self._launcher.is_running(name)
        except ProcessCheckError as exc:
            self.problem(exc.message)
            return
        if running:
            self.notes.append(f"{name}: działa")
            return
        candidates = _candidates(name, step.argv[0], self.process_names())
        if candidates:
            self.problem(f"skip_if_running {name}: działa {', '.join(candidates)}, popraw nazwę")
        else:
            self.notes.append(f"{name}: aplikacja nie działa, nazwy nie sprawdzono")


def unavailable(kind: str) -> str:
    """The problem of a step whose kind has no executor (service or platform capability)."""
    return f"{kind}: niedostępny"


async def check_macro(
    macro: MacroConfig,
    *,
    launcher: AppLauncher | None,
    terminal: Terminal | None,
    available: Collection[str] = STEP_KINDS,
) -> Check:
    """Step kinds without an executor (`available`), step programs in the login shell's `PATH`,
    `skip_if_running` names and tab directories.
    """
    report = _Report(launcher)
    for step in macro.steps:
        if step.KIND not in available:
            report.problem(unavailable(step.KIND))
        elif isinstance(step, LaunchStep):
            await report.program(step.argv[0])
            if step.skip_if_running is not None:
                await report.skip_if_running(step)
        elif isinstance(step, TerminalStep):
            if terminal is None:
                report.problem(NO_TERMINAL)
            else:
                await report.program(terminal.program)
            for tab in step.tabs:
                if not tab.cwd.is_dir():
                    report.problem(f"terminal: brak katalogu {tab.cwd}")
    name = f"makro {macro.id}"
    if report.problems:
        return Check(name, False, "; ".join([*report.problems, *report.caveats]))
    detail = "; ".join([*report.notes, *report.caveats]) or f"{len(macro.steps)} kroków"
    return Check(name, True, detail)


def _excluded(ref: str, patterns: list[str]) -> bool:
    return any(fnmatchcase(ref, pattern) for pattern in patterns)


async def _check_standup_repo(
    repo: Path, patterns: list[str], regex: re.Pattern[str], report: _Report
) -> None:
    try:
        if not await git.is_repo(repo):
            report.problem(f"{repo}: to nie jest repozytorium git")
            return
        refs = await git.remote_refs(repo)
    except GitError as exc:
        report.problem(f"{repo}: {exc}")
        return
    unmatched = [pattern for pattern in patterns if not any(fnmatchcase(r, pattern) for r in refs)]
    if unmatched:
        report.problem(f"{repo.name}: wzorce bez gałęzi: {', '.join(unmatched)}")
    # Branches "that look like main" (§13): outside the patterns, without a ticket key after
    # `origin/`.
    mains = [
        ref.partition("/")[2]
        for ref in refs
        if not fnmatchcase(ref, "*/HEAD")
        and not _excluded(ref, patterns)
        and ticket_from_branch(ref.partition("/")[2], regex) is None
    ]
    if mains:
        examples = ", ".join(mains[:BRANCH_EXAMPLES])
        report.notes.append(
            f"{repo.name}: {len(mains)} gałęzi bez klucza ticketu poza exclude_branches, "
            f"np. {examples}"
        )


async def check_standup(
    standup: StandupConfig, *, branch: BranchInfo | None, jira: JiraSearch | None
) -> Check:
    """Repositories, `exclude_branches` patterns and Jira statuses of the `standup` macro (no
    `git fetch`); without `BranchInfo` the default ticket pattern, without Jira no statuses.
    """
    report = _Report()
    regex = ticket_pattern(branch)
    for repo in standup.repos:
        await _check_standup_repo(repo, standup.exclude_branches, regex, report)
    if jira is not None and jira.available:
        try:
            problem = await jira.check_statuses([standup.from_status, standup.to_status])
        except SourceFailure as exc:
            report.problem(exc.message)
        else:
            if problem is not None:
                report.problem(problem)
    if report.problems:
        return Check("standup", False, "; ".join(report.problems))
    return Check("standup", True, "; ".join(report.notes) or f"{len(standup.repos)} repo")


def check_favorites(macros: MacrosSection, branch_actions: Collection[str]) -> Check:
    """Favorite macros the daemon will publish in the `macros` topic (no I/O)."""
    # Macros available as in the engine: from the config, then `standup`, then the `branch.*`
    # macros of the actions `BranchInfo` registered (`branch.open_ticket` with `atlassian.jira`).
    available = [macro.id for macro in macros.items]
    missing_section = {
        "standup": "standup" if macros.standup is None else None,
        "branch.open_ticket": None if "branch.open_ticket" in branch_actions else "atlassian.jira",
    }
    available += [macro_id for macro_id in BUILTIN_MACRO_IDS if missing_section[macro_id] is None]
    skipped: list[str] = []
    if macros.board is None:
        published = available[:FAVORITES_MAX]
    else:
        published = []
        for macro_id in macros.board.favorites:
            if macro_id in available:
                published.append(macro_id)
            else:
                skipped.append(f"{macro_id} (brak sekcji {missing_section[macro_id]})")
    detail = ", ".join(published) or "brak (tylko „Wszystkie”)"
    if skipped:
        detail += f"; pominięte: {', '.join(skipped)}"
    return Check("ulubione makra", True, detail)


def macros_checks(
    macros: MacrosSection,
    *,
    launcher: AppLauncher | None,
    terminal: Terminal | None,
    available: Collection[str],
    branch: BranchInfo | None,
    jira: JiraSearch | None,
) -> list[DoctorCheck]:
    """Config macros, favorites and `standup` (with its section), one line each."""

    async def macro_line(macro: MacroConfig) -> Sequence[Check]:
        return [await check_macro(macro, launcher=launcher, terminal=terminal, available=available)]

    async def favorites_line() -> Sequence[Check]:
        branch_actions = branch.branch_actions() if branch is not None else frozenset()
        return [check_favorites(macros, branch_actions)]

    checks: list[DoctorCheck] = [partial(macro_line, macro) for macro in macros.items]
    checks.append(favorites_line)
    standup = macros.standup
    if standup is not None:

        async def standup_line() -> Sequence[Check]:
            return [await check_standup(standup, branch=branch, jira=jira)]

        checks.append(standup_line)
    return checks
