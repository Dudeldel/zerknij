"""`doctor`: M7 desktop items (media, mic, macros, standup) and their helpers (spec §4.4, §13)."""

import functools
import os
import shlex
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from tests.helpers.config import make_config
from tests.helpers.fake_dbus import FakeDiscordApp, start_private_bus
from tests.helpers.fake_mpris import ExportPlayer
from tests.helpers.fake_pactl import install_fake_pactl, pid_gone
from tests.helpers.fake_proc import add_process
from tests.helpers.fake_sysstats import add_hwmon, add_net, minimal_tree
from tests.helpers.jira_fixtures import ALL_STATUSES, CREDENTIALS, SITE, jira_config, status_list
from tests.helpers.wait import wait_until
from zerknij import doctor_desktop
from zerknij.config import (
    Config,
    DiscordConfig,
    MacroBoardConfig,
    MacroConfig,
    MediaConfig,
    StandupConfig,
)
from zerknij.core.checks import Check
from zerknij.doctor_desktop import (
    check_discord,
    check_favorites,
    check_macro,
    check_media,
    check_mic,
    check_standup,
    check_system_stats,
    desktop_checks,
)
from zerknij.integrations import git
from zerknij.integrations.git import GitError
from zerknij.platform.linux import launcher as linux_launcher
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux.launcher import LinuxLauncher
from zerknij.platform.linux.media import LinuxMediaControl
from zerknij.platform.linux.microphone import LinuxMicrophone
from zerknij.platform.linux.notifications import LinuxNotificationMonitor
from zerknij.platform.linux.stats import LinuxSystemStats, disk_usage
from zerknij.platform.linux.terminal import LinuxTerminal
from zerknij.secrets import Secrets

PLAYER = MediaConfig(player="testplayer")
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


# --- media ---


async def test_media_with_player_running(
    private_bus: str, players: ExportPlayer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    await players()
    assert await check_media(make_config(media=PLAYER), LinuxMediaControl()) == Check(
        "media (testplayer)", True, "odtwarzacz działa"
    )


async def test_media_without_player(private_bus: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    assert await check_media(make_config(media=PLAYER), LinuxMediaControl()) == Check(
        "media (testplayer)", True, "odtwarzacz nie działa (temat media: available false)"
    )


async def test_media_without_session_bus(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    assert await check_media(Config(), LinuxMediaControl()) == Check(
        "media (spotify)", False, "brak szyny sesji DBus"
    )


async def test_media_without_media_control() -> None:
    assert await check_media(Config(), None) == Check(
        "media (spotify)", False, "Brak MediaControl na tej platformie"
    )


# --- Discord ---


async def test_discord_not_running(private_bus: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    assert await check_discord(LinuxNotificationMonitor()) == Check(
        "Discord", True, "Discord nie działa"
    )


async def test_discord_running(private_bus: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    async with FakeDiscordApp() as app:
        await app.start(private_bus)
        assert await check_discord(LinuxNotificationMonitor()) == Check(
            "Discord", True, "Discord uruchomiony"
        )


async def test_discord_monitor_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    async with start_private_bus(deny_monitor=True) as bus:
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", bus.address)
        assert await check_discord(LinuxNotificationMonitor()) == Check(
            "Discord",
            False,
            "odmowa monitora szyny DBus (org.freedesktop.DBus.Error.AccessDenied)",
        )


async def test_discord_without_session_bus(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", NO_SESSION_BUS)
    assert await check_discord(LinuxNotificationMonitor()) == Check(
        "Discord", False, "brak szyny sesji DBus"
    )


async def test_discord_without_notification_monitor() -> None:
    assert await check_discord(None) == Check(
        "Discord", False, "Brak NotificationMonitor na tej platformie"
    )


# --- mic ---


async def test_mic_with_fake_pactl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install_fake_pactl(tmp_path, monkeypatch)
    assert await check_mic(fake.microphone()) == Check(
        "mic", True, "alsa_input.test, wyciszony: nie"
    )
    fake.set_state(muted=True)
    assert await check_mic(fake.microphone()) == Check(
        "mic", True, "alsa_input.test, wyciszony: tak"
    )
    assert all(call["LC_ALL"] == "C" for call in fake.calls())


async def test_mic_without_program(tmp_path: Path) -> None:
    microphone = LinuxMicrophone(pactl=str(tmp_path / "brak-pactl"))
    assert await check_mic(microphone) == Check("mic", False, "pactl: brak programu")


async def test_mic_without_the_capability() -> None:
    assert await check_mic(None) == Check("mic", False, "Brak Microphone na tej platformie")


async def test_mic_failure_has_no_stderr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install_fake_pactl(tmp_path, monkeypatch)
    fake.set_state(mode="fail")
    assert await check_mic(fake.microphone()) == Check("mic", False, "pactl: kod wyjścia 1")


# --- macro ---


async def test_macro_without_the_capability() -> None:
    steps = ({"launch": {"argv": ["sh"]}}, {"wait": {"seconds": 1}})
    check = await check_macro(macro(*steps), launcher=None, terminal=None)
    assert check == Check("makro startup", False, "Brak AppLauncher na tej platformie")
    check = await check_macro(macro({"wait": {"seconds": 1}}), launcher=None, terminal=None)
    assert check == Check("makro startup", True, "1 kroków")


async def test_macro_terminal_without_the_capability(
    tmp_path: Path, launcher: LinuxLauncher
) -> None:
    step = {"terminal": {"tabs": [{"cwd": str(tmp_path)}]}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert check == Check("makro startup", False, "Brak Terminal na tej platformie")


async def test_macro_with_missing_program(launcher: LinuxLauncher) -> None:
    check = await check_macro(
        macro({"launch": {"argv": ["brakprogramu-ds"]}}), launcher=launcher, terminal=None
    )
    assert check.name == "makro startup"
    assert not check.ok
    assert "brakprogramu-ds: nie ma w PATH powłoki logowania" in check.detail


async def test_macro_with_program_in_path(launcher: LinuxLauncher) -> None:
    check = await check_macro(
        macro({"launch": {"argv": ["sh"]}}, {"wait": {"seconds": 1}}),
        launcher=launcher,
        terminal=None,
    )
    assert check == Check("makro startup", True, "2 kroków")


async def test_macro_running_skip_name_is_a_note(tmp_path: Path, launcher: LinuxLauncher) -> None:
    install_pgrep(tmp_path, 0)
    check = await check_macro(
        macro({"launch": {"argv": ["sh"], "skip_if_running": "Discord"}}),
        launcher=launcher,
        terminal=None,
    )
    assert check == Check("makro startup", True, "Discord: działa")


async def test_macro_wrong_skip_name_with_running_candidate(
    proc: Path, tmp_path: Path, launcher: LinuxLauncher
) -> None:
    install_pgrep(tmp_path, 1)
    add_process(proc, 4242, comm="keepass2")
    add_process(proc, 4243, comm="bash")
    step = {"launch": {"argv": ["keepass2"], "skip_if_running": "KeePass"}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert check.name == "makro startup"
    assert not check.ok
    assert "skip_if_running KeePass: działa keepass2, popraw nazwę" in check.detail


async def test_macro_short_skip_name_does_not_match_substrings(
    proc: Path, tmp_path: Path, launcher: LinuxLauncher
) -> None:
    install_pgrep(tmp_path, 1)
    add_process(proc, 4242, comm="gsd-clipboard")
    step = {"launch": {"argv": ["true"], "skip_if_running": "cli"}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert check == Check("makro startup", True, "cli: aplikacja nie działa, nazwy nie sprawdzono")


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
    assert "skip_if_running" not in check.detail
    assert "cli: aplikacja nie działa, nazwy nie sprawdzono" in check.detail


async def test_macro_short_argv_does_not_match_substrings(
    proc: Path, tmp_path: Path, launcher: LinuxLauncher
) -> None:
    install_pgrep(tmp_path, 1)
    add_process(proc, 4243, comm="bash")
    step = {"launch": {"argv": ["sh"], "skip_if_running": "Zle"}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert check == Check("makro startup", True, "Zle: aplikacja nie działa, nazwy nie sprawdzono")


async def test_macro_candidate_by_argv_basename(
    proc: Path, tmp_path: Path, launcher: LinuxLauncher
) -> None:
    install_pgrep(tmp_path, 1)
    add_process(proc, 4242, comm="keepass2")
    step = {"launch": {"argv": ["/usr/bin/keepass2"], "skip_if_running": "Zle"}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert not check.ok
    assert "skip_if_running Zle: działa keepass2, popraw nazwę" in check.detail


async def test_macro_app_not_running_is_a_note(
    proc: Path, tmp_path: Path, launcher: LinuxLauncher
) -> None:
    install_pgrep(tmp_path, 1)
    add_process(proc, 4243, comm="bash")
    step = {"launch": {"argv": ["true"], "skip_if_running": "KeePass"}}
    check = await check_macro(macro(step), launcher=launcher, terminal=None)
    assert check == Check(
        "makro startup", True, "KeePass: aplikacja nie działa, nazwy nie sprawdzono"
    )


async def test_macro_pgrep_failure_is_a_problem(proc: Path, tmp_path: Path) -> None:
    launcher = LinuxLauncher(
        pgrep=str(tmp_path / "brak-pgrep"), proc=proc, systemctl=str(tmp_path / "fake-systemctl")
    )
    step = {"launch": {"argv": ["sh"], "skip_if_running": "Discord"}}
    assert await check_macro(macro(step), launcher=launcher, terminal=None) == Check(
        "makro startup", False, "pgrep: brak programu"
    )


async def test_macro_terminal_with_missing_cwd(tmp_path: Path, launcher: LinuxLauncher) -> None:
    missing = tmp_path / "brak-katalogu"
    step = {"terminal": {"tabs": [{"cwd": str(tmp_path)}, {"cwd": str(missing)}]}}
    check = await check_macro(macro(step), launcher=launcher, terminal=LinuxTerminal(launcher))
    assert not check.ok
    assert f"terminal: brak katalogu {missing}" in check.detail


async def test_macro_terminal_ok(tmp_path: Path, launcher: LinuxLauncher) -> None:
    # The test guard puts `gnome-terminal` in PATH, so the login shell finds it.
    step = {"terminal": {"tabs": [{"cwd": str(tmp_path), "command": "claude"}]}}
    assert await check_macro(
        macro(step), launcher=launcher, terminal=LinuxTerminal(launcher)
    ) == Check("makro startup", True, "1 kroków")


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
    assert check == Check(
        "makro startup",
        False,
        f"brakprogramu-ds: nie ma w PATH powłoki logowania; terminal: brak katalogu {missing}",
    )


# --- standup ---


def standup(repos: list[Path]) -> StandupConfig:
    return StandupConfig(repos=repos, author_email="ja@example.invalid")


async def test_standup_patterns_and_branches_without_ticket(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, REFS)
    check = await check_standup(make_config(standup=standup([repo])), None)
    assert check.name == "standup"
    assert not check.ok
    assert "wzorce bez gałęzi: origin/HEAD, origin/main, origin/release*" in check.detail
    assert "hotfix" not in check.detail  # notes do not go into the result with problems


async def test_standup_note_lists_branches_without_ticket(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, [*REFS, "origin/HEAD", "origin/main", "origin/release-1"])
    check = await check_standup(make_config(standup=standup([repo])), None)
    assert check == Check(
        "standup",
        True,
        "app: 1 gałęzi bez klucza ticketu poza exclude_branches, np. hotfix-abc",
    )


async def test_standup_note_has_at_most_ten_examples(tmp_path: Path) -> None:
    extra = [f"origin/x{n:02d}" for n in range(12)]
    repo = make_repo(tmp_path, [*REFS, "origin/HEAD", "origin/main", "origin/release-1", *extra])
    check = await check_standup(make_config(standup=standup([repo])), None)
    assert check.ok
    examples = ", ".join(["hotfix-abc", *(f"x{n:02d}" for n in range(9))])
    assert check.detail == (
        f"app: 13 gałęzi bez klucza ticketu poza exclude_branches, np. {examples}"
    )


async def test_standup_repo_that_is_not_git(tmp_path: Path) -> None:
    plain = tmp_path / "zwykly"
    plain.mkdir()
    check = await check_standup(make_config(standup=standup([plain])), None)
    assert check == Check("standup", False, f"{plain}: to nie jest repozytorium git")


async def test_standup_unknown_statuses_from_jira(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    repo = make_repo(tmp_path, [*REFS, "origin/HEAD", "origin/main", "origin/release-1"])
    without_to_test = [name for name in ALL_STATUSES if name != "To Test"]
    respx_mock.get(f"{SITE}/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=status_list(without_to_test))
    )
    config = make_config(standup=standup([repo]), jira=jira_config())
    check = await check_standup(config, Secrets(jira=CREDENTIALS))
    assert not check.ok
    assert 'Jira: nieznane nazwy statusów: "To Test"' in check.detail
    assert "SEKRET" not in check.detail


async def test_standup_known_statuses(tmp_path: Path, respx_mock: respx.MockRouter) -> None:
    repo = make_repo(tmp_path, [*REFS, "origin/HEAD", "origin/main", "origin/release-1"])
    respx_mock.get(f"{SITE}/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=status_list(ALL_STATUSES))
    )
    config = make_config(standup=standup([repo]), jira=jira_config())
    check = await check_standup(config, Secrets(jira=CREDENTIALS))
    assert check.ok


async def test_standup_jira_error_is_a_problem(
    tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    repo = make_repo(tmp_path, [*REFS, "origin/HEAD", "origin/main", "origin/release-1"])
    respx_mock.get(f"{SITE}/rest/api/3/status").mock(
        return_value=httpx.Response(503, text="SEKRET")
    )
    config = make_config(standup=standup([repo]), jira=jira_config())
    check = await check_standup(config, Secrets(jira=CREDENTIALS))
    assert not check.ok
    assert "503" in check.detail
    assert "SEKRET" not in check.detail


# --- computer stats ---------


def tree_stats(tmp_path: Path, *, disk_path: Path | None = None) -> tuple[LinuxSystemStats, Path]:
    """`LinuxSystemStats` on a minimal tree: (stats, sysfs)."""
    proc, sysfs, disk = minimal_tree(tmp_path / "stats")
    stats = LinuxSystemStats(
        proc=proc, sysfs=sysfs, disk_path=disk if disk_path is None else disk_path
    )
    return stats, sysfs


async def test_system_stats_on_minimal_tree(tmp_path: Path) -> None:
    stats, _ = tree_stats(tmp_path)
    check = await check_system_stats(stats)
    disk = tmp_path / "stats" / "disk"
    pct = disk_usage(disk)
    assert pct is not None
    assert check == Check(
        "statystyki komputera",
        True,
        "temperatura CPU: brak czujnika; sieć: brak interfejsów fizycznych; "
        f"dysk {disk}: {pct.pct}%",
    )


async def test_system_stats_with_sensor_and_interfaces(tmp_path: Path) -> None:
    stats, sysfs = tree_stats(tmp_path)
    add_hwmon(sysfs, 0, "coretemp", {"Package id 0": 60000})
    add_net(sysfs, "wlp0s20f3", rx=1, tx=1)
    add_net(sysfs, "enp0s31f6", rx=1, tx=1)
    add_net(sysfs, "docker0", rx=1, tx=1, physical=False)
    check = await check_system_stats(stats)
    assert check.ok
    assert check.detail.startswith(
        "temperatura CPU: coretemp: Package id 0; sieć: enp0s31f6, wlp0s20f3; dysk "
    )


async def test_system_stats_without_disk_data(tmp_path: Path) -> None:
    stats, _ = tree_stats(tmp_path, disk_path=Path("/nonexistent-zerknij"))
    check = await check_system_stats(stats)
    assert check.ok
    assert check.detail.endswith("; dysk /nonexistent-zerknij: brak danych")


@pytest.mark.parametrize(
    ("missing", "message"),
    [("stat", "Brak odczytu /proc/stat"), ("meminfo", "Brak odczytu /proc/meminfo")],
)
async def test_system_stats_unreadable_proc(tmp_path: Path, missing: str, message: str) -> None:
    stats, _ = tree_stats(tmp_path)
    (tmp_path / "stats" / "proc" / missing).unlink()
    assert await check_system_stats(stats) == Check("statystyki komputera", False, message)


async def test_system_stats_without_capability() -> None:
    assert await check_system_stats(None) == Check(
        "statystyki komputera", False, "Brak SystemStats na tej platformie"
    )


# --- desktop_checks ---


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
        discord=DiscordConfig(),
    )
    names = [check.name for check in await desktop_checks(config, None, linux_platform())]
    assert names == [
        "media (spotify)",
        "mic",
        "statystyki komputera",
        "Discord",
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
    names = [check.name for check in await desktop_checks(Config(), None, linux_platform())]
    assert names == ["media (spotify)", "mic", "statystyki komputera", "ulubione makra"]


# --- favorite macros ---


def wait_macros(*ids: str) -> list[MacroConfig]:
    return [macro({"wait": {"seconds": 1}}, macro_id=macro_id) for macro_id in ids]


def test_favorites_from_config() -> None:
    config = make_config(
        macros=wait_macros("startup", "lock", "jira"),
        macro_board=MacroBoardConfig(favorites=["jira", "startup"]),
    )
    assert check_favorites(config) == Check("ulubione makra", True, "jira, startup")


def test_favorites_without_board_are_first_three_available() -> None:
    config = make_config(macros=wait_macros("a", "b", "c", "d"))
    assert check_favorites(config) == Check("ulubione makra", True, "a, b, c")


def test_favorites_default_counts_builtin_after_config_macros() -> None:
    config = make_config(
        macros=wait_macros("a", "b"),
        standup=standup([Path("/r")]),
        jira=jira_config(),
    )
    assert check_favorites(config) == Check("ulubione makra", True, "a, b, standup")


def test_favorites_default_with_jira_only_ends_with_open_ticket() -> None:
    config = make_config(macros=wait_macros("a"), jira=jira_config())
    assert check_favorites(config) == Check("ulubione makra", True, "a, branch.open_ticket")


def test_favorites_skip_standup_without_section() -> None:
    config = make_config(
        macros=wait_macros("demo"),
        macro_board=MacroBoardConfig(favorites=["standup", "demo"]),
    )
    assert check_favorites(config) == Check(
        "ulubione makra", True, "demo; pominięte: standup (brak sekcji standup)"
    )


def test_favorites_skip_open_ticket_without_jira() -> None:
    config = make_config(
        macros=wait_macros("demo"),
        macro_board=MacroBoardConfig(favorites=["demo", "branch.open_ticket"]),
    )
    assert check_favorites(config) == Check(
        "ulubione makra", True, "demo; pominięte: branch.open_ticket (brak sekcji jira)"
    )


def test_favorites_builtin_with_its_section_is_kept() -> None:
    config = make_config(
        standup=standup([Path("/r")]),
        macro_board=MacroBoardConfig(favorites=["standup"]),
    )
    assert check_favorites(config) == Check("ulubione makra", True, "standup")


def test_favorites_empty_list() -> None:
    config = make_config(macros=wait_macros("a"), macro_board=MacroBoardConfig(favorites=[]))
    assert check_favorites(config) == Check("ulubione makra", True, "brak (tylko „Wszystkie”)")


def test_favorites_all_skipped_has_no_published_ids() -> None:
    config = make_config(macro_board=MacroBoardConfig(favorites=["standup"]))
    assert check_favorites(config) == Check(
        "ulubione makra",
        True,
        "brak (tylko „Wszystkie”); pominięte: standup (brak sekcji standup)",
    )


def test_favorites_without_any_macros() -> None:
    assert check_favorites(Config()) == Check("ulubione makra", True, "brak (tylko „Wszystkie”)")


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
    assert check == Check("makro startup", False, "ds-z-terminala: nie ma w PATH powłoki logowania")


async def test_program_in_service_path_is_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launcher: LinuxLauncher
) -> None:
    bin_dir = terminal_only_program(tmp_path, monkeypatch)
    install_systemctl(tmp_path, f"{bin_dir}:/usr/bin:/bin")
    check = await check_macro(
        macro({"launch": {"argv": ["ds-z-terminala"]}}), launcher=launcher, terminal=None
    )
    assert check == Check("makro startup", True, "1 kroków")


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
    assert check == Check(
        "makro startup",
        False,
        f"brakprogramu-ds: nie ma w PATH powłoki logowania; {doctor_desktop.UNKNOWN_SERVICE_PATH}",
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
    assert check == Check(
        "makro startup", False, "cokolwiek: powłoka logowania nie odpowiada w 0.5 s"
    )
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
    assert check == Check(
        "makro startup", True, "Aplikacja: aplikacja nie działa, nazwy nie sprawdzono"
    )
