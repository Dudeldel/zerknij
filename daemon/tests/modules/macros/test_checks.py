"""`doctor` lines of the macros module (macros, favorites, standup) and their helpers (spec §4.4,
§13).
"""

import functools
import os
import re
import shlex
import subprocess
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from tests.helpers.config import make_config, make_secrets
from tests.helpers.doctor_lines import line, name, names
from tests.helpers.fake_pactl import install_fake_pactl, pid_gone
from tests.helpers.fake_proc import add_process
from tests.helpers.jira_fixtures import ALL_STATUSES, CREDENTIALS, SITE, jira_config, status_list
from tests.helpers.texts import pl
from tests.helpers.wait import wait_until
from zerknij.config import Config
from zerknij.contracts.atlassian import JiraSearch
from zerknij.core import git
from zerknij.core.checks import Check
from zerknij.core.git import GitError
from zerknij.doctor import module_checks
from zerknij.modules import atlassian, browser
from zerknij.modules.atlassian import ATLASSIAN_SECTION
from zerknij.modules.atlassian.jira import JiraClient, JiraSearchService
from zerknij.modules.macros import MODULE
from zerknij.modules.macros import checks as macro_checks
from zerknij.modules.macros.checks import (
    check_favorites,
    check_macro,
    check_standup,
)
from zerknij.modules.macros.config import (
    MACROS_SECTION,
    MacroBoardConfig,
    MacroConfig,
    MacrosSection,
    StandupConfig,
)
from zerknij.platform import Platform
from zerknij.platform.linux import launcher as linux_launcher
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux.launcher import LinuxLauncher
from zerknij.platform.linux.terminal import LinuxTerminal

pytestmark = pytest.mark.linux_only

NO_SESSION_BUS = "unix:path=/nonexistent/ds-doctor-desktop-session"
# Fake `pgrep`: exit code from the `code` file next to the script (default 1).
PGREP_SCRIPT = '#!/bin/sh\nexit "$(cat {code})"\n'
GIT_ENV = {
    "GIT_AUTHOR_NAME": "A",
    "GIT_AUTHOR_EMAIL": "ja@example.invalid",
    "GIT_COMMITTER_NAME": "A",
    "GIT_COMMITTER_EMAIL": "ja@example.invalid",
}


def macro(*steps: dict[str, Any], macro_id: str = "startup") -> MacroConfig:
    return MacroConfig.model_validate({"id": macro_id, "label": "Start", "steps": list(steps)})


def install_pgrep(tmp_path: Path, code: int) -> None:
    """The `pgrep` of the `launcher` fixture exits with `code`."""
    code_file = tmp_path / "pgrep-code"
    code_file.write_text(str(code), encoding="utf-8")
    script = tmp_path / "fake-pgrep"
    script.write_text(PGREP_SCRIPT.format(code=code_file), encoding="utf-8")
    script.chmod(0o755)


# Fake `systemctl --user show-environment`: the service environment with the given `PATH`.
SYSTEMCTL_SCRIPT = "#!/bin/sh\nprintf 'LANG=C.UTF-8\\nPATH=%s\\nHOME=/x\\n' {path}\n"


def install_systemctl(tmp_path: Path, path: str) -> Path:
    """The `systemctl` of the `launcher` fixture reports `path` as the service `PATH`."""
    script = tmp_path / "fake-systemctl"
    script.write_text(SYSTEMCTL_SCRIPT.format(path=shlex.quote(path)), encoding="utf-8")
    script.chmod(0o755)
    return script


@pytest.fixture(autouse=True)
def service_path(desktop_guard: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Service environment has the test's `PATH` (with the guard); real `systemctl` is not run,
    also not by the launcher of `linux_platform()`.
    """
    script = install_systemctl(tmp_path, os.environ["PATH"])
    monkeypatch.setattr(
        "zerknij.platform.linux.LinuxLauncher",
        functools.partial(LinuxLauncher, systemctl=str(script)),
    )


@pytest.fixture
def proc(tmp_path: Path) -> Path:
    root = tmp_path / "proc"
    root.mkdir()
    return root


@pytest.fixture
def launcher(tmp_path: Path, proc: Path) -> LinuxLauncher:
    """Fake `pgrep` (`install_pgrep`), fake `systemctl` (`install_systemctl`) and `proc`."""
    return LinuxLauncher(
        pgrep=str(tmp_path / "fake-pgrep"),
        proc=proc,
        systemctl=str(tmp_path / "fake-systemctl"),
    )


# --- git: is_repo, remote_refs ---


def git_run(repo: Path, *args: str) -> str:
    env = {**GIT_ENV, "PATH": os.environ["PATH"], "HOME": str(repo.parent)}
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env
    )
    return result.stdout.strip()


def make_repo(tmp_path: Path, branches: list[str]) -> Path:
    """A repo with one commit and remote branches `refs/remotes/<name>` (no fetch)."""
    repo = tmp_path / "app"
    repo.mkdir()
    git_run(repo, "init", "-b", "DEMO-1-x")
    git_run(repo, "commit", "--allow-empty", "-m", "start")
    sha = git_run(repo, "rev-parse", "HEAD")
    for branch in branches:
        git_run(repo, "update-ref", f"refs/remotes/{branch}", sha)
    return repo


REFS = [
    "origin/master",
    "origin/develop",
    "origin/DEMO-1-x",
    "origin/stable-2026",
    "origin/hotfix-abc",
]


async def test_is_repo_and_remote_refs(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, REFS)
    assert await git.is_repo(repo) is True
    assert await git.remote_refs(repo) == sorted(REFS)
    plain = tmp_path / "zwykly-katalog"
    plain.mkdir()
    assert await git.is_repo(plain) is False
    assert await git.is_repo(tmp_path / "brak") is False


async def test_remote_refs_of_repo_without_remotes_is_empty(tmp_path: Path) -> None:
    assert await git.remote_refs(make_repo(tmp_path, [])) == []


async def test_is_repo_without_git_program_is_git_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(git, "GIT", str(tmp_path / "brak-gita"))
    with pytest.raises(GitError):
        await git.is_repo(tmp_path)


# --- macro ---


async def test_macro_without_the_capability() -> None:
    steps = ({"launch": {"argv": ["sh"]}}, {"wait": {"seconds": 1}})
    check = await check_macro(macro(*steps), launcher=None, terminal=None)
    assert line(check) == "✘ makro startup: Brak AppLauncher na tej platformie"
    check = await check_macro(macro({"wait": {"seconds": 1}}), launcher=None, terminal=None)
    assert line(check) == "✔ makro startup: 1 kroków"


async def test_macro_terminal_without_the_capability(
    tmp_path: Path, launcher: LinuxLauncher
) -> None:
    step = {"terminal": {"tabs": [{"cwd": str(tmp_path)}]}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert line(check) == "✘ makro startup: Brak Terminal na tej platformie"


async def test_macro_with_missing_program(launcher: LinuxLauncher) -> None:
    check = await check_macro(
        macro({"launch": {"argv": ["brakprogramu-ds"]}}), launcher=launcher, terminal=None
    )
    assert line(check).startswith("✘ makro startup: ")
    assert "brakprogramu-ds: nie ma w PATH powłoki logowania" in line(check)


async def test_macro_skip_if_running_without_launcher() -> None:
    step = {"launch": {"argv": ["sh"], "skip_if_running": "Discord"}}
    check = await check_macro(macro(step), launcher=None, terminal=None)
    assert line(check) == "✘ makro startup: Brak AppLauncher na tej platformie"


async def test_macro_with_program_in_path(launcher: LinuxLauncher) -> None:
    check = await check_macro(
        macro({"launch": {"argv": ["sh"]}}, {"wait": {"seconds": 1}}),
        launcher=launcher,
        terminal=None,
    )
    assert line(check) == "✔ makro startup: 2 kroków"


async def test_macro_running_skip_name_is_a_note(tmp_path: Path, launcher: LinuxLauncher) -> None:
    install_pgrep(tmp_path, 0)
    check = await check_macro(
        macro({"launch": {"argv": ["sh"], "skip_if_running": "Discord"}}),
        launcher=launcher,
        terminal=None,
    )
    assert line(check) == "✔ makro startup: Discord: działa"


async def test_macro_wrong_skip_name_with_running_candidate(
    proc: Path, tmp_path: Path, launcher: LinuxLauncher
) -> None:
    install_pgrep(tmp_path, 1)
    add_process(proc, 4242, comm="keepass2")
    add_process(proc, 4243, comm="bash")
    step = {"launch": {"argv": ["keepass2"], "skip_if_running": "KeePass"}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert line(check).startswith("✘ makro startup: ")
    assert "skip_if_running KeePass: działa keepass2, popraw nazwę" in line(check)


async def test_macro_short_skip_name_does_not_match_substrings(
    proc: Path, tmp_path: Path, launcher: LinuxLauncher
) -> None:
    install_pgrep(tmp_path, 1)
    add_process(proc, 4242, comm="gsd-clipboard")
    step = {"launch": {"argv": ["true"], "skip_if_running": "cli"}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert line(check) == "✔ makro startup: cli: aplikacja nie działa, nazwy nie sprawdzono"


async def test_macro_keepass_as_cli_with_clipboard_process(
    proc: Path, tmp_path: Path, launcher: LinuxLauncher
) -> None:
    """`skip_if_running: cli` with argv `keepass2` (decision 5): KeePass off, `gsd-clipboard` on."""
    install_pgrep(tmp_path, 1)
    add_process(proc, 4242, comm="gsd-clipboard")
    # A fake `keepass2` in the service PATH, so the check doesn't depend on the machine.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "keepass2").write_text("#!/bin/sh\n", encoding="utf-8")
    (bin_dir / "keepass2").chmod(0o755)
    install_systemctl(tmp_path, f"{bin_dir}:{os.environ['PATH']}")
    report_step = {"launch": {"argv": ["keepass2"], "skip_if_running": "cli"}}
    check = await check_macro(macro(report_step), launcher=launcher, terminal=None)
    assert "skip_if_running" not in line(check)
    assert "cli: aplikacja nie działa, nazwy nie sprawdzono" in line(check)


async def test_macro_short_argv_does_not_match_substrings(
    proc: Path, tmp_path: Path, launcher: LinuxLauncher
) -> None:
    install_pgrep(tmp_path, 1)
    add_process(proc, 4243, comm="bash")
    step = {"launch": {"argv": ["sh"], "skip_if_running": "Zle"}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert line(check) == "✔ makro startup: Zle: aplikacja nie działa, nazwy nie sprawdzono"


async def test_macro_candidate_by_argv_basename(
    proc: Path, tmp_path: Path, launcher: LinuxLauncher
) -> None:
    install_pgrep(tmp_path, 1)
    add_process(proc, 4242, comm="keepass2")
    step = {"launch": {"argv": ["/usr/bin/keepass2"], "skip_if_running": "Zle"}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert not check.ok
    assert "skip_if_running Zle: działa keepass2, popraw nazwę" in line(check)


async def test_macro_app_not_running_is_a_note(
    proc: Path, tmp_path: Path, launcher: LinuxLauncher
) -> None:
    install_pgrep(tmp_path, 1)
    add_process(proc, 4243, comm="bash")
    step = {"launch": {"argv": ["true"], "skip_if_running": "KeePass"}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert line(check) == "✔ makro startup: KeePass: aplikacja nie działa, nazwy nie sprawdzono"


async def test_macro_pgrep_failure_is_a_problem(proc: Path, tmp_path: Path) -> None:
    launcher = LinuxLauncher(
        pgrep=str(tmp_path / "brak-pgrep"), proc=proc, systemctl=str(tmp_path / "fake-systemctl")
    )
    step = {"launch": {"argv": ["sh"], "skip_if_running": "Discord"}}
    assert (
        line(await check_macro(macro(step), launcher=launcher, terminal=None))
        == "✘ makro startup: pgrep: brak programu"
    )


async def test_macro_terminal_with_missing_cwd(tmp_path: Path, launcher: LinuxLauncher) -> None:
    missing = tmp_path / "brak-katalogu"
    step = {"terminal": {"tabs": [{"cwd": str(tmp_path)}, {"cwd": str(missing)}]}}
    check = await check_macro(macro(step), launcher=launcher, terminal=LinuxTerminal(launcher))
    assert not check.ok
    assert f"terminal: brak katalogu {missing}" in line(check)


async def test_macro_terminal_ok(tmp_path: Path, launcher: LinuxLauncher) -> None:
    # The test guard puts `gnome-terminal` in PATH, so the login shell finds it.
    step = {"terminal": {"tabs": [{"cwd": str(tmp_path), "command": "claude"}]}}
    check = await check_macro(macro(step), launcher=launcher, terminal=LinuxTerminal(launcher))
    assert line(check) == "✔ makro startup: 1 kroków"


async def test_macro_problems_are_joined_and_hide_notes(
    tmp_path: Path, launcher: LinuxLauncher
) -> None:
    install_pgrep(tmp_path, 0)
    missing = tmp_path / "brak"
    check = await check_macro(
        macro(
            {"launch": {"argv": ["sh"], "skip_if_running": "Discord"}},
            {"launch": {"argv": ["brakprogramu-ds"]}},
            {"terminal": {"tabs": [{"cwd": str(missing)}]}},
        ),
        launcher=launcher,
        terminal=LinuxTerminal(launcher),
    )
    assert (
        line(check)
        == f"✘ makro startup: brakprogramu-ds: nie ma w PATH powłoki logowania; terminal: brak katalogu {missing}"
    )


# --- standup ---


def standup(repos: list[Path]) -> StandupConfig:
    return StandupConfig(repos=repos, author_email="ja@example.invalid")


def jira_search(http: httpx.AsyncClient) -> JiraSearch:
    """The atlassian module's `JiraSearch` for `atlassian.jira` from the fixtures."""
    jira = jira_config()
    return JiraSearchService(
        JiraClient(http, api_url=jira.api_url, credentials=CREDENTIALS), jira.site
    )


async def test_standup_patterns_and_branches_without_ticket(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, REFS)
    check = await check_standup(standup([repo]), branch=None, jira=None)
    assert line(check).startswith("✘ standup: ")
    assert "wzorce bez gałęzi: origin/HEAD, origin/main, origin/release*" in line(check)
    assert "hotfix" not in line(check)  # notes do not go into the result with problems


async def test_standup_note_lists_branches_without_ticket(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, [*REFS, "origin/HEAD", "origin/main", "origin/release-1"])
    check = await check_standup(standup([repo]), branch=None, jira=None)
    assert (
        line(check)
        == "✔ standup: app: 1 gałęzi bez klucza ticketu poza exclude_branches, np. hotfix-abc"
    )


async def test_standup_note_has_at_most_ten_examples(tmp_path: Path) -> None:
    extra = [f"origin/x{n:02d}" for n in range(12)]
    repo = make_repo(tmp_path, [*REFS, "origin/HEAD", "origin/main", "origin/release-1", *extra])
    check = await check_standup(standup([repo]), branch=None, jira=None)
    examples = ", ".join(["hotfix-abc", *(f"x{n:02d}" for n in range(9))])
    assert line(check) == (
        f"✔ standup: app: 13 gałęzi bez klucza ticketu poza exclude_branches, np. {examples}"
    )


async def test_standup_repo_with_missing_git_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(git, "GIT", str(tmp_path / "nie-ma-takiego-git"))
    repo = tmp_path / "app"
    repo.mkdir()
    check = await check_standup(standup([repo]), branch=None, jira=None)
    assert line(check) == f"✘ standup: {repo}: git: brak programu git"


async def test_standup_repo_that_is_not_git(tmp_path: Path) -> None:
    plain = tmp_path / "zwykly"
    plain.mkdir()
    check = await check_standup(standup([plain]), branch=None, jira=None)
    assert line(check) == f"✘ standup: {plain}: to nie jest repozytorium git"


async def test_standup_unknown_statuses_from_jira(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    repo = make_repo(tmp_path, [*REFS, "origin/HEAD", "origin/main", "origin/release-1"])
    without_to_test = [status for status in ALL_STATUSES if status != "To Test"]
    respx_mock.get(f"{SITE}/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=status_list(without_to_test))
    )
    async with httpx.AsyncClient() as http:
        check = await check_standup(standup([repo]), branch=None, jira=jira_search(http))
    assert not check.ok
    assert 'Jira: nieznane nazwy statusów: "To Test"' in line(check)
    assert "SEKRET" not in line(check)


async def test_standup_known_statuses(tmp_path: Path, respx_mock: respx.MockRouter) -> None:
    repo = make_repo(tmp_path, [*REFS, "origin/HEAD", "origin/main", "origin/release-1"])
    respx_mock.get(f"{SITE}/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=status_list(ALL_STATUSES))
    )
    async with httpx.AsyncClient() as http:
        check = await check_standup(standup([repo]), branch=None, jira=jira_search(http))
    assert check.ok


async def test_standup_jira_error_is_a_problem(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    repo = make_repo(tmp_path, [*REFS, "origin/HEAD", "origin/main", "origin/release-1"])
    respx_mock.get(f"{SITE}/rest/api/3/status").mock(
        return_value=httpx.Response(503, text="SEKRET")
    )
    async with httpx.AsyncClient() as http:
        check = await check_standup(standup([repo]), branch=None, jira=jira_search(http))
    assert not check.ok
    assert "503" in line(check)
    assert "SEKRET" not in line(check)


# --- the module's lines (as `doctor` runs them) ---


async def module_lines(config: Config, platform: Platform) -> list[Check]:
    """The macros module's `doctor` lines: built as in `doctor` (alone, without other modules)."""
    regular, optional = await module_checks(config, None, platform, (MODULE,))
    assert optional == []
    return regular


async def test_desktop_checks_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    install_fake_pactl(tmp_path, monkeypatch)
    repo = make_repo(tmp_path, REFS)
    config = make_config(
        macros=[
            macro({"wait": {"seconds": 1}}),
            macro({"wait": {"seconds": 1}}, macro_id="drugie"),
        ],
        standup=standup([repo]),
    )
    assert names(await module_lines(config, linux_platform())) == [
        "makro startup",
        "makro drugie",
        "ulubione makra",
        "standup",
    ]


async def test_desktop_checks_without_macros_and_standup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    install_fake_pactl(tmp_path, monkeypatch)
    assert names(await module_lines(Config(), linux_platform())) == ["ulubione makra"]


# --- favorite macros ---


def section(config: Config) -> MacrosSection:
    macros = config.section(MACROS_SECTION)
    assert macros is not None  # enabled by default
    return macros


def branch_actions(config: Config) -> frozenset[str]:
    """`BranchInfo.branch_actions()` of the atlassian module for this config (Jira only)."""
    jira = config.section(ATLASSIAN_SECTION)
    return frozenset({"branch.open_ticket"}) if jira is not None and jira.jira else frozenset()


def wait_macros(*ids: str) -> list[MacroConfig]:
    return [macro({"wait": {"seconds": 1}}, macro_id=macro_id) for macro_id in ids]


def test_favorites_from_config() -> None:
    config = make_config(
        macros=wait_macros("startup", "lock", "jira"),
        macro_board=MacroBoardConfig(favorites=["jira", "startup"]),
    )
    assert (
        line(check_favorites(section(config), branch_actions(config)))
        == "✔ ulubione makra: jira, startup"
    )


def test_favorites_without_board_are_first_three_available() -> None:
    config = make_config(macros=wait_macros("a", "b", "c", "d"))
    assert (
        line(check_favorites(section(config), branch_actions(config)))
        == "✔ ulubione makra: a, b, c"
    )


def test_favorites_default_counts_builtin_after_config_macros() -> None:
    config = make_config(
        macros=wait_macros("a", "b"),
        standup=standup([Path("/r")]),
        jira=jira_config(),
    )
    assert (
        line(check_favorites(section(config), branch_actions(config)))
        == "✔ ulubione makra: a, b, standup"
    )


def test_favorites_default_with_jira_only_ends_with_open_ticket() -> None:
    config = make_config(macros=wait_macros("a"), jira=jira_config())
    assert (
        line(check_favorites(section(config), branch_actions(config)))
        == "✔ ulubione makra: a, branch.open_ticket, settings.open"
    )


def test_favorites_skip_standup_without_section() -> None:
    config = make_config(
        macros=wait_macros("demo"),
        macro_board=MacroBoardConfig(favorites=["standup", "demo"]),
    )
    assert (
        line(check_favorites(section(config), branch_actions(config)))
        == "✔ ulubione makra: demo; pominięte: standup (brak sekcji standup)"
    )


def test_favorites_skip_open_ticket_without_jira() -> None:
    config = make_config(
        macros=wait_macros("demo"),
        macro_board=MacroBoardConfig(favorites=["demo", "branch.open_ticket"]),
    )
    assert (
        line(check_favorites(section(config), branch_actions(config)))
        == "✔ ulubione makra: demo; pominięte: branch.open_ticket (brak sekcji atlassian.jira)"
    )


def test_favorites_builtin_with_its_section_is_kept() -> None:
    config = make_config(
        standup=standup([Path("/r")]),
        macro_board=MacroBoardConfig(favorites=["standup"]),
    )
    assert (
        line(check_favorites(section(config), branch_actions(config)))
        == "✔ ulubione makra: standup"
    )


def test_favorites_empty_list() -> None:
    config = make_config(macros=wait_macros("a"), macro_board=MacroBoardConfig(favorites=[]))
    assert (
        line(check_favorites(section(config), branch_actions(config)))
        == "✔ ulubione makra: brak (tylko „Wszystkie”)"
    )


def test_favorites_all_skipped_has_no_published_ids() -> None:
    config = make_config(macro_board=MacroBoardConfig(favorites=["standup"]))
    assert (
        line(check_favorites(section(config), branch_actions(config)))
        == "✔ ulubione makra: brak (tylko „Wszystkie”); pominięte: standup (brak sekcji standup)"
    )


def test_favorites_without_any_macros() -> None:
    # Only the built-in that needs no module.
    assert line(check_favorites(MacrosSection(), frozenset())) == "✔ ulubione makra: settings.open"


# --- service PATH and the program check limit ---


def terminal_only_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Program `ds-z-terminala` only in the terminal's `PATH` (like `claude` from nvm)."""
    bin_dir = tmp_path / "terminal-bin"
    bin_dir.mkdir()
    program = bin_dir / "ds-z-terminala"
    program.write_text("#!/bin/sh\n", encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return bin_dir


async def test_program_only_in_terminal_path_is_a_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launcher: LinuxLauncher
) -> None:
    terminal_only_program(tmp_path, monkeypatch)
    install_systemctl(tmp_path, "/usr/bin:/bin")
    check = await check_macro(
        macro({"launch": {"argv": ["ds-z-terminala"]}}), launcher=launcher, terminal=None
    )
    assert line(check) == "✘ makro startup: ds-z-terminala: nie ma w PATH powłoki logowania"


async def test_program_in_service_path_is_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launcher: LinuxLauncher
) -> None:
    bin_dir = terminal_only_program(tmp_path, monkeypatch)
    install_systemctl(tmp_path, f"{bin_dir}:/usr/bin:/bin")
    check = await check_macro(
        macro({"launch": {"argv": ["ds-z-terminala"]}}), launcher=launcher, terminal=None
    )
    assert line(check) == "✔ makro startup: 1 kroków"


async def test_without_systemctl_terminal_path_is_used_with_a_caveat(
    proc: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terminal_only_program(tmp_path, monkeypatch)
    launcher = LinuxLauncher(proc=proc, systemctl=str(tmp_path / "brak-systemctl"))
    check = await check_macro(
        macro({"launch": {"argv": ["ds-z-terminala"]}}, {"launch": {"argv": ["brakprogramu-ds"]}}),
        launcher=launcher,
        terminal=None,
    )
    assert (
        line(check)
        == f"✘ makro startup: brakprogramu-ds: nie ma w PATH powłoki logowania; {pl(macro_checks.UNKNOWN_SERVICE_PATH)}"
    )


async def test_hanging_login_shell_is_killed_with_its_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launcher: LinuxLauncher
) -> None:
    pid_file = tmp_path / "child.pid"
    hanging = ("sh", "-c", f"sleep 30 & echo $! > {shlex.quote(str(pid_file))}; wait", "sh")
    monkeypatch.setattr(linux_launcher, "_COMMAND_CHECK", hanging)
    monkeypatch.setattr(linux_launcher, "COMMAND_CHECK_TIMEOUT_S", 0.5)
    check = await check_macro(
        macro({"launch": {"argv": ["cokolwiek"]}}), launcher=launcher, terminal=None
    )
    assert line(check) == "✘ makro startup: cokolwiek: powłoka logowania nie odpowiada w 0.5 s"
    child = int(pid_file.read_text(encoding="utf-8"))
    await wait_until(lambda: pid_gone(child), timeout=3)


async def test_generic_launcher_in_argv_does_not_give_candidates(
    proc: Path, tmp_path: Path, launcher: LinuxLauncher
) -> None:
    install_pgrep(tmp_path, 1)
    add_process(proc, 4243, comm="bash")
    add_process(proc, 4244, comm="bashtop")
    step = {"launch": {"argv": ["bash", "-c", "true"], "skip_if_running": "Aplikacja"}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert line(check) == "✔ makro startup: Aplikacja: aplikacja nie działa, nazwy nie sprawdzono"


async def test_process_names_are_read_off_the_loop(
    proc: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launcher: LinuxLauncher
) -> None:
    # A /proc scan blocks; the daemon's loop runs these checks too (the settings panel's status).
    install_pgrep(tmp_path, 1)
    add_process(proc, 4243, comm="spotify")
    threads: list[threading.Thread] = []
    read = launcher.process_names

    def recorded() -> set[str]:
        threads.append(threading.current_thread())
        return read()

    monkeypatch.setattr(launcher, "process_names", recorded)
    step = {"launch": {"argv": ["spotify"], "skip_if_running": "Spotify"}}
    await check_macro(macro(step), launcher=launcher, terminal=None)
    assert threads and threading.main_thread() not in threads


# --- step kinds without an executor ---


async def test_macro_step_kind_without_executor_is_unavailable() -> None:
    steps = (
        {"browser.tabs": {"tabs": ["https://mail.google.com/"]}},
        {"browser.tab_group": {"title": "t", "color": "blue", "urls": ["https://x.example/"]}},
        {"wait": {"seconds": 1}},
    )
    check = await check_macro(
        macro(*steps), launcher=None, terminal=None, available={"action", "wait"}
    )
    assert (
        line(check) == "✘ makro startup: browser.tabs: niedostępny; browser.tab_group: niedostępny"
    )


async def test_unavailable_kind_is_reported_once_without_its_other_checks(
    launcher: LinuxLauncher,
) -> None:
    steps = (
        {"launch": {"argv": ["brakprogramu-ds"], "skip_if_running": "brak"}},
        {"launch": {"argv": ["inny-brak-ds"]}},
    )
    check = await check_macro(macro(*steps), launcher=launcher, terminal=None, available={"wait"})
    assert line(check) == "✘ makro startup: launch: niedostępny"


# --- the module's lines with the atlassian services ---


class Branch:
    """`BranchInfo` with a custom pattern and the Jira `branch.*` action."""

    pattern = re.compile(r"^feature/([A-Z]+-\d+)")

    def ticket_from_branch(self, branch: str) -> str | None:
        return None

    def branch_actions(self) -> frozenset[str]:
        return frozenset({"branch.open_ticket"})


async def test_standup_uses_the_branch_info_pattern(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, [*REFS, "origin/HEAD", "origin/main", "origin/release-1"])
    check = await check_standup(standup([repo]), branch=Branch(), jira=None)
    assert (
        line(check)
        == "✔ standup: app: 2 gałęzi bez klucza ticketu poza exclude_branches, np. DEMO-1-x, hotfix-abc"
    )


def test_favorites_follow_the_branch_actions() -> None:
    config = make_config(
        macros=wait_macros("demo"),
        macro_board=MacroBoardConfig(favorites=["demo", "branch.open_ticket"]),
    )
    actions = Branch().branch_actions()
    assert (
        line(check_favorites(section(config), actions))
        == "✔ ulubione makra: demo, branch.open_ticket"
    )


async def test_module_lines_with_atlassian_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, respx_mock: respx.MockRouter
) -> None:
    """Built as in `doctor` with the browser and atlassian modules: favorites from `BranchInfo`,
    standup statuses through `JiraSearch` (credentials from secrets.yaml).
    """
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    install_fake_pactl(tmp_path, monkeypatch)
    without_to_test = [status for status in ALL_STATUSES if status != "To Test"]
    respx_mock.get(f"{SITE}/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=status_list(without_to_test))
    )
    respx_mock.route(url__startswith=SITE).mock(return_value=httpx.Response(503))
    repo = make_repo(tmp_path, [*REFS, "origin/HEAD", "origin/main", "origin/release-1"])
    config = make_config(
        macros=wait_macros("demo"),
        macro_board=MacroBoardConfig(favorites=["branch.open_ticket", "demo"]),
        standup=standup([repo]),
        jira=jira_config(),
    )
    modules = (browser.MODULE, atlassian.MODULE, MODULE)
    regular, _ = await module_checks(
        config, make_secrets(jira=CREDENTIALS), linux_platform(), modules
    )
    by_name = {name(check): check for check in regular}
    assert line(by_name["makro demo"]) == "✔ makro demo: 1 kroków"
    assert line(by_name["ulubione makra"]) == "✔ ulubione makra: branch.open_ticket, demo"
    assert line(by_name["standup"]).startswith(
        '✘ standup: Jira: nieznane nazwy statusów: "To Test"'
    )
    assert names(regular)[-3:] == ["makro demo", "ulubione makra", "standup"]
