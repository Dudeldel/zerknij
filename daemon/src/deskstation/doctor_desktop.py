"""Kontrole pulpitu w `deskstation doctor` (M7, spec §4.4, §13).

Pozycje: media, mic, statystyki komputera, Discord, makra, ulubione makra i `standup`.

Wynik trafia tylko do terminala użytkownika. `doctor` niczego nie uruchamia poza poleceniami do
odczytu (`systemctl --user show-environment`, `bash -lc 'command -v …'`, `pgrep`, `pactl get-*`,
`git rev-parse` i `for-each-ref`) i nie robi `git fetch`.
"""

import asyncio
import contextlib
import os
import signal
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path

from dbus_fast import BusType
from dbus_fast.aio import MessageBus

from deskstation.actions.branch import ticket_from_branch
from deskstation.config import BUILTIN_MACRO_IDS, Config, LaunchStep, MacroConfig, TerminalStep
from deskstation.core.errors import SourceFailure
from deskstation.doctor import Check
from deskstation.integrations import git, pactl, procs, sysstats
from deskstation.integrations.dbus_util import (
    CALL_TIMEOUT_S,
    DBusCallError,
    become_monitor,
    connect,
    connection_pid,
    list_names,
    name_owner,
)
from deskstation.integrations.git import GitError
from deskstation.integrations.http_client import make_http_client
from deskstation.integrations.jira import JiraClient
from deskstation.integrations.launcher import LOGIN_SHELL_PREFIX
from deskstation.integrations.pactl import PactlError
from deskstation.integrations.procs import ProcessCheckError
from deskstation.integrations.sysstats import SysStatsError
from deskstation.integrations.terminal import GNOME_TERMINAL
from deskstation.macros.look import FAVORITES_MAX
from deskstation.secrets import Secrets
from deskstation.sources.discord import is_discord_pid, monitor_handler
from deskstation.sources.discord_logic import MONITOR_RULES
from deskstation.sources.jira import find_unknown_statuses, format_unknown_statuses

COMMAND_CHECK_TIMEOUT_S = 5.0
# Stała modułu, żeby testy mogły podstawić atrapę (czytana w chwili wywołania).
SYSTEMCTL = "systemctl"
SYSTEMCTL_TIMEOUT_S = 5.0
UNKNOWN_SERVICE_PATH = (
    "PATH usługi nieznany (systemctl --user show-environment), sprawdzono PATH terminala"
)
# Ta sama powłoka logowania co przy `launch` (decyzja 3); ostatnie "bash" to `$0`.
_COMMAND_CHECK = (LOGIN_SHELL_PREFIX[0], "-lc", 'command -v -- "$1"', "bash")
# Jądro obcina nazwę procesu do tylu znaków.
_COMM_MAX = 15
# Najkrótszy `basename(argv[0])`, który dopasowuje się podłańcuchem nazwy procesu.
_MIN_SUBSTRING = 4
# Interpretery i programy uruchamiające inne programy: ich nazwa nie mówi, jaka to aplikacja.
_GENERIC_PROGRAMS = frozenset(
    {"bash", "sh", "dash", "zsh", "env", "snap", "flatpak", "python", "python3", "node"}
)
BRANCH_EXAMPLES = 10
NO_SESSION_BUS = "brak szyny sesji DBus"


async def check_media(config: Config) -> Check:
    """Czy odtwarzacz z `media.player` ma swoją nazwę na szynie sesji (limit 2 s)."""
    name = f"media ({config.media.player})"
    try:
        bus = await asyncio.wait_for(connect(None, BusType.SESSION), CALL_TIMEOUT_S)
    except Exception:
        return Check(name, False, NO_SESSION_BUS)
    try:
        owner = await name_owner(bus, config.media.bus_name)
    except DBusCallError:
        return Check(name, False, NO_SESSION_BUS)
    finally:
        bus.disconnect()
    if owner is None:
        return Check(name, True, "odtwarzacz nie działa (temat media: available false)")
    return Check(name, True, "odtwarzacz działa")


async def check_discord() -> Check:
    """Czy szyna sesji pozwala na monitor (jak źródło `discord`) i czy Discord działa."""
    name = "Discord"
    buses: list[MessageBus] = []
    try:
        for _ in range(2):
            try:
                buses.append(await asyncio.wait_for(connect(None, BusType.SESSION), CALL_TIMEOUT_S))
            except Exception:
                return Check(name, False, NO_SESSION_BUS)
        monitor, queries = buses
        # Podsłuchane wiadomości są odrzucane; handler pilnuje, żeby monitor nic nie wysłał.
        monitor.add_message_handler(monitor_handler(monitor, lambda _msg: None))
        try:
            await become_monitor(monitor, MONITOR_RULES)
        except DBusCallError as exc:
            return Check(name, False, f"odmowa monitora szyny DBus ({exc.name})")
        try:
            names = [bus_name for bus_name in await list_names(queries) if bus_name.startswith(":")]
            for bus_name in names:
                if is_discord_pid(await connection_pid(queries, bus_name)):
                    return Check(name, True, "Discord uruchomiony")
        except DBusCallError:
            return Check(name, False, NO_SESSION_BUS)
        return Check(name, True, "Discord nie działa")
    finally:
        for bus in buses:
            bus.disconnect()


async def check_mic() -> Check:
    try:
        source = await pactl.get_default_source()
        muted = await pactl.get_source_mute()
    except PactlError as exc:
        return Check("mic", False, exc.message)
    return Check("mic", True, f"{source}, wyciszony: {'tak' if muted else 'nie'}")


def _system_stats_check() -> Check:
    name = "statystyki komputera"
    try:
        sysstats.read_cpu_times(sysstats.PROC)
        sysstats.read_memory(sysstats.PROC)
    except SysStatsError as exc:
        return Check(name, False, str(exc))
    sensor = sysstats.find_cpu_sensor(sysstats.SYSFS)
    interfaces = sysstats.physical_interfaces(sysstats.SYSFS)
    disk = sysstats.disk_usage(sysstats.DISK_PATH)
    detail = (
        f"temperatura CPU: {sensor.description if sensor else 'brak czujnika'}; "
        f"sieć: {', '.join(interfaces) or 'brak interfejsów fizycznych'}; "
        f"dysk {sysstats.DISK_PATH}: {f'{disk.pct}%' if disk else 'brak danych'}"
    )
    return Check(name, True, detail)


async def check_system_stats() -> Check:
    """Czujnik temperatury, interfejsy sieci i dysk tematu `system` (odczyty plików w wątku)."""
    return await asyncio.to_thread(_system_stats_check)


def _kill_group(process: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)


async def _service_path() -> str | None:
    """`PATH` usługi z `systemctl --user show-environment`; `None`, gdy nie da się go odczytać.

    Usługa (i `launch`) startuje z `PATH` menedżera `systemd --user`, a nie terminala, z którego
    wywołano `doctor`: programy dopisane do `PATH` np. przez nvm w `.bashrc` usługa nie widzi.
    """
    try:
        process = await asyncio.create_subprocess_exec(
            SYSTEMCTL,
            "--user",
            "show-environment",
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return None
    try:
        async with asyncio.timeout(SYSTEMCTL_TIMEOUT_S):
            stdout, _ = await process.communicate()
    except TimeoutError:
        return None
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    if process.returncode != 0:
        return None
    for line in stdout.decode(errors="replace").splitlines():
        if line.startswith("PATH="):
            return line.removeprefix("PATH=")
    return None


async def _login_shell_problem(program: str, path: str) -> str | None:
    """Problem, gdy powłoka logowania z `PATH` równym `path` nie znajduje `program`.

    Tak `launch` uruchomi program z usługi (decyzja 3).
    """
    try:
        process = await asyncio.create_subprocess_exec(
            *_COMMAND_CHECK,
            program,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "PATH": path},
            # Własna grupa: przy limicie ginie też wszystko, co uruchomiły pliki profilu.
            start_new_session=True,
        )
    except OSError:
        return f"{_COMMAND_CHECK[0]}: brak programu"
    try:
        async with asyncio.timeout(COMMAND_CHECK_TIMEOUT_S):
            code = await process.wait()
    except TimeoutError:
        return f"{program}: powłoka logowania nie odpowiada w {COMMAND_CHECK_TIMEOUT_S:g} s"
    finally:
        if process.returncode is None:
            _kill_group(process)
            await process.wait()
    if code != 0:
        return f"{program}: nie ma w PATH powłoki logowania"
    return None


def _candidates(name: str, argv0: str, names: set[str]) -> list[str]:
    """Działające procesy, które mogą być aplikacją z kroku (spec §10.2), bez względu na litery.

    Kandydat ma nazwę równą `name` albo `basename(argv[0])` (obciętej do 15 znaków jak w jądrze)
    albo zawiera tę drugą, gdy ma co najmniej `_MIN_SUBSTRING` znaków. Sama `name` nie
    dopasowuje się podłańcuchem: krótkie nazwy jak `cli` pasowałyby do `gsd-clipboard`. Gdy
    `argv[0]` to interpreter albo program uruchamiający (`bash`, `env`, `snap`…), liczy się
    tylko `name`.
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
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.notes: list[str] = []
        # Uwagi pokazywane zawsze, także obok problemów.
        self.caveats: list[str] = []
        self._programs: dict[str, str | None] = {}
        self._names: set[str] | None = None
        self._path: str | None = None

    def problem(self, text: str) -> None:
        if text not in self.problems:
            self.problems.append(text)

    async def _login_path(self) -> str:
        if self._path is None:
            path = await _service_path()
            if path is None:
                self.caveats.append(UNKNOWN_SERVICE_PATH)
                path = os.environ.get("PATH", os.defpath)
            self._path = path
        return self._path

    async def program(self, program: str) -> None:
        if program not in self._programs:
            self._programs[program] = await _login_shell_problem(program, await self._login_path())
        problem = self._programs[program]
        if problem is not None:
            self.problem(problem)

    def process_names(self) -> set[str]:
        if self._names is None:
            try:
                self._names = procs.process_names()
            except OSError:
                self._names = set()
        return self._names

    async def skip_if_running(self, step: LaunchStep) -> None:
        name = step.skip_if_running
        assert name is not None
        try:
            running = await procs.is_running(name)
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


async def check_macro(macro: MacroConfig) -> Check:
    """Programy kroków w `PATH` powłoki logowania, nazwy `skip_if_running` i katalogi kart."""
    report = _Report()
    for step in macro.steps:
        if isinstance(step, LaunchStep):
            await report.program(step.argv[0])
            if step.skip_if_running is not None:
                await report.skip_if_running(step)
        elif isinstance(step, TerminalStep):
            await report.program(GNOME_TERMINAL)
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
    # Gałęzie „wyglądające na główne” (§13): poza wzorcami, bez klucza ticketu po `origin/`.
    regex = config.branch.pattern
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
    """Repozytoria, wzorce `exclude_branches` i statusy Jiry makra `standup` (bez `git fetch`)."""
    standup = config.standup
    assert standup is not None
    report = _Report()
    for repo in standup.repos:
        await _check_standup_repo(repo, standup.exclude_branches, config, report)
    if config.jira is not None and secrets is not None and secrets.jira is not None:
        async with make_http_client() as http:
            client = JiraClient(http, api_url=config.jira.api_url, credentials=secrets.jira)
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
    """Ulubione makra, które daemon opublikuje w temacie `macros` (bez wejścia-wyjścia)."""
    # Makra dostępne jak w daemonie: z configu, potem `standup`, potem `branch.open_ticket`.
    available = [macro.id for macro in config.macros]
    missing_section = {
        "standup": "standup" if config.standup is None else None,
        "branch.open_ticket": "jira" if config.jira is None else None,
    }
    available += [macro_id for macro_id in BUILTIN_MACRO_IDS if missing_section[macro_id] is None]
    skipped: list[str] = []
    if config.macro_board is None:
        published = available[:FAVORITES_MAX]
    else:
        published = []
        for macro_id in config.macro_board.favorites:
            if macro_id in available:
                published.append(macro_id)
            else:
                skipped.append(f"{macro_id} (brak sekcji {missing_section[macro_id]})")
    detail = ", ".join(published) or "brak (tylko „Wszystkie”)"
    if skipped:
        detail += f"; pominięte: {', '.join(skipped)}"
    return Check("ulubione makra", True, detail)


async def desktop_checks(config: Config, secrets: Secrets | None) -> list[Check]:
    """`media`, `mic`, statystyki komputera, Discord (przy sekcji), makra z configu, ulubione
    i `standup` (przy sekcji)."""
    checks = [await check_media(config), await check_mic(), await check_system_stats()]
    if config.discord is not None:
        checks.append(await check_discord())
    for macro in config.macros:
        checks.append(await check_macro(macro))
    checks.append(check_favorites(config))
    if config.standup is not None:
        checks.append(await check_standup(config, secrets))
    return checks
