"""Desktop checks in `zerknij doctor` (M7, spec §4.4, §13).

Entries: media, mic, computer stats, Discord, macros, favorite macros and `standup`.

The result goes only to the user's terminal. `doctor` runs nothing apart from read-only commands
(`systemctl --user show-environment`, `bash -lc 'command -v …'`, `pgrep`, `pactl get-*`, `git
rev-parse` and `for-each-ref`) and does no `git fetch`.
"""

import asyncio
import os
from fnmatch import fnmatchcase
from pathlib import Path

from zerknij.config import (
    BUILTIN_MACRO_IDS,
    DISCORD_SECTION,
    MACROS_SECTION,
    MEDIA_SECTION,
    Config,
    LaunchStep,
    MacroConfig,
    MacrosSection,
    TerminalStep,
)
from zerknij.core import git
from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.git import GitError
from zerknij.core.http import make_http_client
from zerknij.macros.look import FAVORITES_MAX
from zerknij.modules.atlassian import ATLASSIAN_SECTION
from zerknij.modules.atlassian.branch import ticket_from_branch
from zerknij.modules.atlassian.config import AtlassianSection
from zerknij.modules.atlassian.jira import (
    JiraClient,
    find_unknown_statuses,
    format_unknown_statuses,
)
from zerknij.platform import Capability, Platform
from zerknij.platform.launcher import AppLauncher, ProcessCheckError
from zerknij.platform.media import MediaControl, MediaError
from zerknij.platform.microphone import Microphone, MicrophoneError
from zerknij.platform.notifications import DENIED, NotificationMonitor, NotificationMonitorError
from zerknij.platform.stats import StatsError, SystemStats
from zerknij.platform.terminal import Terminal
from zerknij.secrets import Secrets
from zerknij.sources.discord_logic import DISCORD_COMM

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
    {"bash", "sh", "dash", "zsh", "env", "snap", "flatpak", "python", "python3", "node"}
)
BRANCH_EXAMPLES = 10
NO_SESSION_BUS = "brak szyny sesji DBus"
NO_LAUNCHER = f"Brak {Capability.AppLauncher} na tej platformie"
NO_TERMINAL = f"Brak {Capability.Terminal} na tej platformie"


def _atlassian(config: Config) -> AtlassianSection:
    # An absent section reads as one without jira, bitbucket and dev_repo.
    return config.section(ATLASSIAN_SECTION) or AtlassianSection()


def _macros(config: Config) -> MacrosSection:
    macros = config.section(MACROS_SECTION)
    assert macros is not None  # enabled by default
    return macros


async def check_media(config: Config, media: MediaControl | None) -> Check:
    """Whether the player from `media.player` is running (2 s limit)."""
    media_config = config.section(MEDIA_SECTION)
    assert media_config is not None  # enabled by default
    name = f"media ({media_config.player})"
    if media is None:
        return Check(name, False, f"Brak {Capability.MediaControl} na tej platformie")
    try:
        running = await media.player_running(media_config.player)
    except MediaError:
        return Check(name, False, NO_SESSION_BUS)
    if not running:
        return Check(name, True, "odtwarzacz nie działa (temat media: available false)")
    return Check(name, True, "odtwarzacz działa")


async def check_discord(notifications: NotificationMonitor | None) -> Check:
    """Whether the session bus allows a monitor (like the `discord` source) and whether Discord
    is running.
    """
    name = "Discord"
    if notifications is None:
        return Check(name, False, f"Brak {Capability.NotificationMonitor} na tej platformie")
    try:
        running = await notifications.app_running(DISCORD_COMM)
    except NotificationMonitorError as exc:
        if exc.kind == DENIED:
            return Check(name, False, f"odmowa monitora szyny DBus ({exc.detail})")
        return Check(name, False, NO_SESSION_BUS)
    return Check(name, True, "Discord uruchomiony" if running else "Discord nie działa")


async def check_mic(microphone: Microphone | None) -> Check:
    if microphone is None:
        return Check("mic", False, f"Brak {Capability.Microphone} na tej platformie")
    try:
        source = await microphone.default_source()
        muted = await microphone.is_muted()
    except MicrophoneError as exc:
        return Check("mic", False, exc.message)
    return Check("mic", True, f"{source}, wyciszony: {'tak' if muted else 'nie'}")


async def check_system_stats(stats: SystemStats | None) -> Check:
    """Temperature sensor, network interfaces and disk of the `system` topic (file reads in a
    thread).
    """
    name = "statystyki komputera"
    if stats is None:
        return Check(name, False, f"Brak {Capability.SystemStats} na tej platformie")
    try:
        detail = await asyncio.to_thread(stats.describe)
    except StatsError as exc:
        return Check(name, False, str(exc))
    return Check(name, True, detail)


def _candidates(name: str, argv0: str, names: set[str]) -> list[str]:
    """Running processes that may be the application of a step (spec §10.2), case-insensitive.

    A candidate has a name equal to `name` or to `basename(argv[0])` (truncated to 15 characters as
    in the kernel), or contains the latter when it has at least `_MIN_SUBSTRING` characters. `name`
    alone does not match as a substring: short names like `cli` would match `gsd-clipboard`. When
    `argv[0]` is an interpreter or a launcher (`bash`, `env`, `snap`…), only `name` counts.
    """
    program = Path(argv0).name.lower()[:_COMM_MAX]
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


async def check_macro(
    macro: MacroConfig, *, launcher: AppLauncher | None, terminal: Terminal | None
) -> Check:
    """Step programs in the login shell's `PATH`, `skip_if_running` names and tab directories."""
    report = _Report(launcher)
    for step in macro.steps:
        if isinstance(step, LaunchStep):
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
    repo: Path, patterns: list[str], config: Config, report: _Report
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
    regex = _atlassian(config).branch.pattern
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


async def check_standup(config: Config, secrets: Secrets | None) -> Check:
    """Repositories, `exclude_branches` patterns and Jira statuses of the `standup` macro (no
    `git fetch`).
    """
    standup = _macros(config).standup
    assert standup is not None
    report = _Report()
    for repo in standup.repos:
        await _check_standup_repo(repo, standup.exclude_branches, config, report)
    jira = _atlassian(config).jira
    atlassian_secrets = secrets.section(ATLASSIAN_SECTION) if secrets is not None else None
    credentials = atlassian_secrets.jira if atlassian_secrets is not None else None
    if jira is not None and credentials is not None:
        async with make_http_client() as http:
            client = JiraClient(http, api_url=jira.api_url, credentials=credentials)
            try:
                known = await client.status_names()
            except SourceFailure as exc:
                report.problem(exc.message)
            else:
                unknown = find_unknown_statuses([standup.from_status, standup.to_status], known)
                if unknown:
                    report.problem(format_unknown_statuses(unknown))
    if report.problems:
        return Check("standup", False, "; ".join(report.problems))
    return Check("standup", True, "; ".join(report.notes) or f"{len(standup.repos)} repo")


def check_favorites(config: Config) -> Check:
    """Favorite macros the daemon will publish in the `macros` topic (no I/O)."""
    # Macros available as in the daemon: from the config, then `standup`, then `branch.open_ticket`.
    macros = _macros(config)
    available = [macro.id for macro in macros.items]
    missing_section = {
        "standup": "standup" if macros.standup is None else None,
        "branch.open_ticket": "atlassian.jira" if _atlassian(config).jira is None else None,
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


async def desktop_checks(
    config: Config, secrets: Secrets | None, platform: Platform
) -> list[Check]:
    """`media`, `mic`, computer stats, Discord (with its section), config macros, favorites and
    `standup` (with its section)."""
    checks = [
        await check_media(config, platform.media),
        await check_mic(platform.microphone),
        await check_system_stats(platform.stats),
    ]
    macros = _macros(config)
    if config.section(DISCORD_SECTION) is not None:
        checks.append(await check_discord(platform.notifications))
    for macro in macros.items:
        checks.append(
            await check_macro(macro, launcher=platform.launcher, terminal=platform.terminal)
        )
    checks.append(check_favorites(config))
    if macros.standup is not None:
        checks.append(await check_standup(config, secrets))
    return checks
