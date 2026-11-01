"""`WindowsLauncher`: fake process list, registry and `Popen`, except where a real child is the
point (a `sys.executable` child, and `cmd.exe` running a batch file written to `tmp_path`).
"""

import asyncio
import contextlib
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pytest

from tests.helpers.wait import wait_until
from zerknij.platform.launcher import AppLauncher, LaunchError, ProcessCheckError
from zerknij.platform.windows import launcher as launcher_module
from zerknij.platform.windows import launcher_logic
from zerknij.platform.windows.launcher import WindowsLauncher

pytestmark = pytest.mark.windows_only

MACHINE_ENV = r"HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
USER_ENV = r"HKCU\Environment"
APP_PATHS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

# A child that records its pid and its parent's (the venv's `python.exe` is a launcher), then
# sleeps; the bound makes sure it ends by itself if a test cannot clean up.
SLEEPER = """\
import os, sys, time
with open(sys.argv[1], "w") as pid_file:
    pid_file.write(f"{os.getpid()} {os.getppid()}")
time.sleep(60)
"""


class FakePopen:
    """A started process that reports `code` from `poll()` (`None`: still running)."""

    def __init__(self, code: int | None) -> None:
        self.code = code
        self.pid = 4242

    def poll(self) -> int | None:
        return self.code


class RecordingPopen:
    def __init__(self, code: int | None = None, error: OSError | None = None) -> None:
        self.calls: list[tuple[Any, dict[str, Any]]] = []
        self.code = code
        self.error = error

    def __call__(self, args: Any, **kwargs: Any) -> FakePopen:
        self.calls.append((args, kwargs))
        if self.error is not None:
            raise self.error
        return FakePopen(self.code)


def program(directory: Path, name: str = "prog.exe") -> Path:
    """An existing file `shutil.which` finds; a fake `popen` never runs it."""
    path = directory / name
    path.write_bytes(b"")
    return path


def processes_of(*items: tuple[str | None, str | None]) -> Any:
    """A fake `psutil.process_iter`: processes with `name` and `username` in `info`."""

    def process_iter(attrs: list[str]) -> Iterator[Any]:
        assert attrs == ["name", "username"]
        for name, username in items:
            yield SimpleNamespace(info={"name": name, "username": username})

    return process_iter


@pytest.fixture(autouse=True)
def current_user(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USERNAME", "ala")


@contextlib.contextmanager
def killing(pid_file: Path) -> Iterator[None]:
    """Whatever the sleeper recorded is ended at the end, also after a failed assertion."""
    try:
        yield
    finally:
        if pid_file.exists():
            for pid in map(int, pid_file.read_text().split()):
                with contextlib.suppress(psutil.Error):
                    psutil.Process(pid).kill()


def test_is_an_app_launcher() -> None:
    launcher: AppLauncher = WindowsLauncher(processes=processes_of(), read_registry=lambda *_: None)
    assert launcher is not None


async def test_launch_detached_sys_executable_child_outlives_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher_module, "LAUNCH_CHECK_S", 0.3)
    script = tmp_path / "sleeper.py"
    script.write_text(SLEEPER)
    pid_file = tmp_path / "pids.txt"
    flags: list[int] = []

    def popen(args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        flags.append(kwargs["creationflags"])
        return subprocess.Popen(args, **kwargs)

    with killing(pid_file):
        await WindowsLauncher(popen=popen).launch([sys.executable, str(script), str(pid_file)])
        await wait_until(lambda: pid_file.exists() and pid_file.read_text().count(" ") == 1, 10)
        pid = int(pid_file.read_text().split()[0])
        assert psutil.pid_exists(pid)
    assert flags == [subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP]


async def test_launch_passes_arguments_streams_and_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher_module, "LAUNCH_CHECK_S", 0.01)
    monkeypatch.setenv("ZERKNIJ_KEEP", "kept")
    popen = RecordingPopen()
    exe = program(tmp_path)
    await WindowsLauncher(popen=popen).launch(
        [str(exe), "--flag", "two words"], env={"ZERKNIJ_NEW": "1"}, login_shell=True
    )
    ((args, kwargs),) = popen.calls
    assert args == [str(exe), "--flag", "two words"]
    assert kwargs["stdin"] == kwargs["stdout"] == kwargs["stderr"] == subprocess.DEVNULL
    assert kwargs["env"]["ZERKNIJ_KEEP"] == "kept"
    assert kwargs["env"]["ZERKNIJ_NEW"] == "1"


async def test_launch_without_env_inherits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launcher_module, "LAUNCH_CHECK_S", 0.01)
    popen = RecordingPopen()
    await WindowsLauncher(popen=popen).launch([str(program(tmp_path))])
    assert popen.calls[0][1]["env"] is None


async def test_launch_finds_the_program_in_the_path_of_env(tmp_path: Path) -> None:
    directory = tmp_path / "bin"
    directory.mkdir()
    exe = program(directory, "tool.exe")
    popen = RecordingPopen(code=0)
    await WindowsLauncher(popen=popen).launch(["tool"], env={"PATH": str(directory)})
    ((found,),) = [popen.calls[0][0]]
    assert found.casefold() == str(exe).casefold()  # `PATHEXT` spells the suffix


async def test_program_not_found(tmp_path: Path) -> None:
    popen = RecordingPopen()
    with pytest.raises(LaunchError) as excinfo:
        await WindowsLauncher(popen=popen).launch(["zerknij-no-such-program"])
    assert str(excinfo.value) == "Nie znaleziono programu zerknij-no-such-program w PATH"
    with pytest.raises(LaunchError) as excinfo:
        await WindowsLauncher(popen=popen).launch([str(tmp_path / "missing" / "Spotify.exe")])
    assert str(excinfo.value) == "Nie znaleziono programu Spotify.exe w PATH"
    assert popen.calls == []


async def test_empty_argv() -> None:
    with pytest.raises(ValueError):
        await WindowsLauncher(popen=RecordingPopen()).launch([])


async def test_early_exit_code(tmp_path: Path) -> None:
    exe = program(tmp_path, "crash.exe")
    with pytest.raises(LaunchError) as excinfo:
        await WindowsLauncher(popen=RecordingPopen(code=3)).launch([str(exe)])
    assert str(excinfo.value) == "Program crash.exe zakończył się kodem 3 zaraz po uruchomieniu"


async def test_early_exit_with_code_zero_is_a_success(tmp_path: Path) -> None:
    await WindowsLauncher(popen=RecordingPopen(code=0)).launch([str(program(tmp_path))])


async def test_early_exit_is_noticed_within_the_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher_module, "LAUNCH_CHECK_S", 5.0)
    exe = program(tmp_path, "late.exe")
    process = FakePopen(None)

    async def exit_soon() -> None:
        await asyncio.sleep(0.1)
        process.code = 7

    task = asyncio.create_task(exit_soon())
    with pytest.raises(LaunchError, match="kodem 7"):
        await WindowsLauncher(popen=lambda *_a, **_k: process).launch([str(exe)])
    await task


async def test_a_running_program_is_waited_for_only_the_check_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher_module, "LAUNCH_CHECK_S", 0.05)
    loop = asyncio.get_running_loop()
    started = loop.time()
    await WindowsLauncher(popen=RecordingPopen(code=None)).launch([str(program(tmp_path))])
    assert 0.04 <= loop.time() - started < 2


async def test_popen_failure(tmp_path: Path) -> None:
    exe = program(tmp_path, "broken.exe")
    popen = RecordingPopen(error=OSError(193, "secret detail"))
    with pytest.raises(LaunchError) as excinfo:
        await WindowsLauncher(popen=popen).launch([str(exe)])
    assert str(excinfo.value) == "Nie udało się uruchomić programu broken.exe"


async def test_cmd_file_through_cmd_and_metacharacters_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher_module, "LAUNCH_CHECK_S", 10.0)
    directory = tmp_path / "with space"
    directory.mkdir()
    out = tmp_path / "out.txt"
    script = directory / "echo args.cmd"
    script.write_text(f'@echo off\r\n> "{out}" echo %~1 / %~2\r\n')
    await WindowsLauncher().launch([str(script), "one", "two words"])
    assert out.read_text().strip() == "one / two words"
    out.unlink()
    for bad in ('a"b', "a&b", "a|b", "a<b", "a>b", "a^b", "%PATH%", "a!b", "a\nb"):
        with pytest.raises(LaunchError) as excinfo:
            await WindowsLauncher().launch([str(script), bad])
        assert str(excinfo.value) == "Program echo args.cmd: argument niedozwolony dla skryptu .cmd"
    assert not out.exists()  # nothing ran for the refused arguments


async def test_cmd_file_is_started_through_cmd_exe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launcher_module, "LAUNCH_CHECK_S", 0.01)
    script = program(tmp_path, "tool.BAT")
    popen = RecordingPopen()
    await WindowsLauncher(popen=popen).launch([str(script), "x"])
    assert popen.calls[0][0] == launcher_logic.cmd_command(str(script), ["x"])


async def test_is_running_case_insensitive_without_exe() -> None:
    launcher = WindowsLauncher(
        processes=processes_of(("Spotify.exe", "PC\\ala"), ("chrome.exe", "PC\\ala"))
    )
    assert await launcher.is_running("spotify")
    assert await launcher.is_running("SPOTIFY.EXE")
    assert await launcher.is_running("Chrome")
    assert not await launcher.is_running("chromium")
    assert not await launcher.is_running("Spoti")


async def test_is_running_ignores_other_users_and_unreadable_processes() -> None:
    launcher = WindowsLauncher(
        processes=processes_of(
            ("Discord.exe", "PC\\ola"),
            ("Slack.exe", None),
            (None, "PC\\ala"),
            ("KeePass.exe", "PC\\ala"),
        )
    )
    assert not await launcher.is_running("Discord")
    assert not await launcher.is_running("Slack")
    assert await launcher.is_running("KeePass")


async def test_is_running_failure_names_only_the_exception_class() -> None:
    def broken(attrs: list[str]) -> Iterator[Any]:
        raise PermissionError("C:\\secret\\path")

    with pytest.raises(ProcessCheckError) as excinfo:
        await WindowsLauncher(processes=broken).is_running("Spotify")
    assert excinfo.value.message == "psutil: PermissionError"
    assert "secret" not in str(excinfo.value)


async def test_is_running_failure_while_iterating() -> None:
    def broken(attrs: list[str]) -> Iterator[Any]:
        yield SimpleNamespace(info={"name": "a.exe", "username": "PC\\ala"})
        raise psutil.AccessDenied(1)

    with pytest.raises(ProcessCheckError) as excinfo:
        await WindowsLauncher(processes=broken).is_running("Spotify")
    assert excinfo.value.message == "psutil: AccessDenied"


def test_process_names_of_current_user_only() -> None:
    launcher = WindowsLauncher(
        processes=processes_of(
            ("Spotify.exe", "PC\\ala"),
            ("python", "PC\\ala"),
            ("Discord.exe", "PC\\ola"),
            ("svchost.exe", None),
            (None, "PC\\ala"),
        )
    )
    assert launcher.process_names() == {"Spotify", "python"}


def test_process_names_failure_is_an_empty_hint() -> None:
    def broken(attrs: list[str]) -> Iterator[Any]:
        raise OSError("gone")

    assert WindowsLauncher(processes=broken).process_names() == set()


async def test_service_path_from_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    monkeypatch.setenv("USERPROFILE", r"C:\Users\ala")
    values = {
        (MACHINE_ENV, "Path"): r"%SystemRoot%\system32;C:\Tools;;",
        (USER_ENV, "Path"): r"%USERPROFILE%\bin;C:\Tools2",
    }
    launcher = WindowsLauncher(read_registry=lambda key, name: values.get((key, name)))
    assert await launcher.service_path() == (
        r"C:\Windows\system32;C:\Tools;C:\Users\ala\bin;C:\Tools2"
    )


async def test_service_path_with_one_side_missing() -> None:
    only_user = {(USER_ENV, "Path"): r"C:\u"}
    launcher = WindowsLauncher(read_registry=lambda key, name: only_user.get((key, name)))
    assert await launcher.service_path() == r"C:\u"
    only_machine = {(MACHINE_ENV, "Path"): r"C:\m"}
    launcher = WindowsLauncher(read_registry=lambda key, name: only_machine.get((key, name)))
    assert await launcher.service_path() == r"C:\m"


async def test_service_path_unknown() -> None:
    assert await WindowsLauncher(read_registry=lambda *_: None).service_path() is None


def registry(**apps: str) -> Any:
    """A fake reader of App Paths default values by key (`HKLM\\...\\chrome.exe`)."""
    return lambda key, name: apps.get(key) if name == "" else None


def test_browser_command_chrome_then_edge() -> None:
    chrome = f"HKLM\\{APP_PATHS}\\chrome.exe"
    edge = f"HKLM\\{APP_PATHS}\\msedge.exe"
    assert WindowsLauncher(
        read_registry=registry(**{chrome: CHROME, edge: EDGE})
    ).browser_command() == [CHROME]
    assert WindowsLauncher(read_registry=registry(**{edge: EDGE})).browser_command() == [EDGE]
    assert WindowsLauncher(read_registry=registry()).browser_command() is None


def test_browser_command_user_installation_wins_and_value_is_cleaned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\ala\AppData\Local")
    apps = {
        f"HKCU\\{APP_PATHS}\\chrome.exe": r'"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"',
        f"HKLM\\{APP_PATHS}\\chrome.exe": CHROME,
    }
    command = WindowsLauncher(read_registry=registry(**apps)).browser_command()
    assert command == [r"C:\Users\ala\AppData\Local\Google\Chrome\Application\chrome.exe"]


async def test_program_problem(tmp_path: Path) -> None:
    directory = tmp_path / "bin"
    directory.mkdir()
    program(directory, "keepass.exe")
    launcher = WindowsLauncher()
    assert await launcher.program_problem("keepass", str(directory)) is None
    assert await launcher.program_problem("keepass.exe", str(directory)) is None
    assert await launcher.program_problem("spotify", str(directory)) == "spotify: nie ma w PATH"
    assert await launcher.program_problem("keepass", str(tmp_path)) == "keepass: nie ma w PATH"
    assert await launcher.program_problem(str(directory / "keepass.exe"), "") is None
