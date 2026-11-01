"""`doctor` lines of the macros module (M7, spec §4.4, §13): each config macro, the favorite
macros and `standup`.

The result goes only to the user's terminal. `doctor` runs nothing apart from read-only commands
(`systemctl --user show-environment`, `bash -lc 'command -v …'`, `pgrep`, `pactl get-*`, `git
rev-parse` and `for-each-ref`) and does no `git fetch`.
"""

import asyncio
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
from zerknij.core.i18n import Message, Param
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

UNKNOWN_SERVICE_PATH = Message("macros.check.unknown_service_path")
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
NO_LAUNCHER = Message("check.no_capability", {"capability": str(Capability.AppLauncher)})
NO_TERMINAL = Message("check.no_capability", {"capability": str(Capability.Terminal)})


def _runtime(text: str) -> Message:
    """A text that came from a failure at run time (a platform or git error), as it is."""
    return Message("check.message", {"message": text})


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
        self.problems: list[Message] = []
        self.notes: list[Message] = []
        # Notes are always shown, also next to problems.
        self.caveats: list[Message] = []
        self._programs: dict[str, str | None] = {}
        self._names: set[str] | None = None
        self._path: str | None = None

    def problem(self, message: Message) -> None:
        if message not in self.problems:
            self.problems.append(message)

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
            self.problem(_runtime(problem))

    async def process_names(self) -> set[str]:
        if self._names is None:
            assert self._launcher is not None  # checked by the caller
            try:
                # A /proc scan: in a thread, as the daemon's loop runs these checks too.
                self._names = await asyncio.to_thread(self._launcher.process_names)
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
            self.problem(_runtime(exc.message))
            return
        if running:
            self.notes.append(Message("macros.check.running", {"name": name}))
            return
        candidates = _candidates(name, step.argv[0], await self.process_names())
        if candidates:
            self.problem(
                Message(
                    "macros.check.fix_skip_if_running", {"name": name, "candidates": candidates}
                )
            )
        else:
            self.notes.append(Message("macros.check.not_running", {"name": name}))


def unavailable(kind: str) -> Message:
    """The problem of a step whose kind has no executor (service or platform capability)."""
    return Message("macros.check.kind_unavailable", {"kind": kind})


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
                    report.problem(Message("macros.check.no_directory", {"path": str(tab.cwd)}))
    name_params: dict[str, Param] = {"id": macro.id}
    if report.problems:
        problems = [*report.problems, *report.caveats]
        return Check(
            "macros.check_name.macro",
            False,
            "macros.check.problems",
            {"problems": problems},
            name_params=name_params,
        )
    if notes := [*report.notes, *report.caveats]:
        return Check(
            "macros.check_name.macro",
            True,
            "macros.check.notes",
            {"notes": notes},
            name_params=name_params,
        )
    return Check(
        "macros.check_name.macro",
        True,
        "macros.check.steps",
        {"count": len(macro.steps)},
        name_params=name_params,
    )


def _excluded(ref: str, patterns: list[str]) -> bool:
    return any(fnmatchcase(ref, pattern) for pattern in patterns)


async def _check_standup_repo(
    repo: Path, patterns: list[str], regex: re.Pattern[str], report: _Report
) -> None:
    try:
        if not await git.is_repo(repo):
            report.problem(Message("macros.check.not_a_repo", {"repo": str(repo)}))
            return
        refs = await git.remote_refs(repo)
    except GitError as exc:
        report.problem(Message("macros.check.repo_error", {"repo": str(repo), "message": str(exc)}))
        return
    unmatched = [pattern for pattern in patterns if not any(fnmatchcase(r, pattern) for r in refs)]
    if unmatched:
        report.problem(
            Message("macros.check.unmatched_patterns", {"repo": repo.name, "patterns": unmatched})
        )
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
        report.notes.append(
            Message(
                "macros.check.main_like_branches",
                {"repo": repo.name, "count": len(mains), "examples": mains[:BRANCH_EXAMPLES]},
            )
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
            report.problem(_runtime(exc.message))
        else:
            if problem is not None:
                report.problem(_runtime(problem))
    if report.problems:
        return Check(
            "macros.check_name.standup",
            False,
            "macros.check.problems",
            {"problems": report.problems},
        )
    if report.notes:
        return Check(
            "macros.check_name.standup", True, "macros.check.notes", {"notes": report.notes}
        )
    return Check(
        "macros.check_name.standup", True, "macros.check.repos", {"count": len(standup.repos)}
    )


def check_favorites(macros: MacrosSection, branch_actions: Collection[str]) -> Check:
    """Favorite macros the daemon will publish in the `macros` topic (no I/O)."""
    # Macros available as in the engine: from the config, then `standup`, then the `branch.*`
    # macros of the actions `BranchInfo` registered (`branch.open_ticket` with `atlassian.jira`),
    # then `settings.open` (always).
    available = [macro.id for macro in macros.items]
    missing_section = {
        "standup": "standup" if macros.standup is None else None,
        "branch.open_ticket": None if "branch.open_ticket" in branch_actions else "atlassian.jira",
        "settings.open": None,
    }
    available += [macro_id for macro_id in BUILTIN_MACRO_IDS if missing_section[macro_id] is None]
    skipped: list[Message] = []
    if macros.board is None:
        published = available[:FAVORITES_MAX]
    else:
        published = []
        for macro_id in macros.board.favorites:
            if macro_id in available:
                published.append(macro_id)
            else:
                skipped.append(
                    Message(
                        "macros.check.favorite_skipped",
                        {"macro": macro_id, "section": str(missing_section[macro_id])},
                    )
                )
    shown: Param = published or Message("macros.check.favorites_none")
    if skipped:
        return Check(
            "macros.check_name.favorites",
            True,
            "macros.check.favorites_skipped",
            {"published": shown, "skipped": skipped},
        )
    return Check(
        "macros.check_name.favorites", True, "macros.check.favorites", {"published": shown}
    )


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
