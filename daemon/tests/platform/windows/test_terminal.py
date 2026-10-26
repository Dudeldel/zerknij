"""`WindowsTerminal`: a fake launcher and a fake process list, never real processes."""

from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import psutil
import pytest

from zerknij.platform.terminal import Terminal, TerminalTabSpec
from zerknij.platform.windows.terminal import WindowsTerminal
from zerknij.platform.windows.terminal_logic import wt_argv

pytestmark = pytest.mark.windows_only

USER = "HARDPC"
REPO = Path(r"C:\Users\HARDPC\work\app")


class RecordingLauncher:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        assert env is None
        self.calls.append(list(argv))


class FakeProcess:
    """What `process_iter` yields: `info`, `cmdline()` and `parent()` (each may raise)."""

    def __init__(
        self,
        name: str | None,
        cmdline: list[str] | Exception,
        *,
        username: str | None = f"DESKTOP-X\\{USER}",
        parent: str | Exception | None = "WindowsTerminal.exe",
    ) -> None:
        self.info = {"name": name, "username": username}
        self._cmdline = cmdline
        self._parent = parent

    def cmdline(self) -> list[str]:
        if isinstance(self._cmdline, Exception):
            raise self._cmdline
        return self._cmdline

    def parent(self) -> Any:
        if isinstance(self._parent, Exception):
            raise self._parent
        if self._parent is None:
            return None
        return FakeProcess(self._parent, [])

    def name(self) -> str | None:
        return self.info["name"]


def shell(marker: str, command: str | None = None) -> list[str]:
    script = f"$env:ZERKNIJ_TAB='{marker}'"
    if command is not None:
        script += f"; {command}"
    return ["powershell", "-NoExit", "-Command", script]


def processes_of(*items: Any) -> Any:
    def process_iter(attrs: list[str]) -> Iterator[Any]:
        assert attrs == ["name", "username"]
        yield from items

    return process_iter


@pytest.fixture(autouse=True)
def username(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USERNAME", USER)


def test_program_and_protocol() -> None:
    terminal: Terminal = WindowsTerminal(RecordingLauncher(), processes=processes_of())
    assert terminal.program == "wt.exe"


async def test_open_tabs_launches_wt_argv() -> None:
    launcher = RecordingLauncher()
    terminal = WindowsTerminal(launcher, processes=processes_of())
    tabs = [
        (TerminalTabSpec(cwd=REPO, command="git status"), "m/0/0"),
        (TerminalTabSpec(cwd=REPO), "m/0/1"),
    ]
    await terminal.open_tabs(tabs)
    assert launcher.calls == [wt_argv(tabs)]


def test_running_markers_only_from_tab_shells() -> None:
    processes = processes_of(
        FakeProcess("powershell.exe", shell("m/1/0", "git status")),
        FakeProcess("PowerShell.EXE", shell("m/1/1")),
        # Another step's tab, or another macro.
        FakeProcess("powershell.exe", shell("m/2/0")),
        FakeProcess("powershell.exe", shell("other/1/0")),
        # Not a tab shell: another program, another user, an unknown user, another parent.
        FakeProcess("pwsh.exe", shell("m/1/2")),
        FakeProcess("cmd.exe", shell("m/1/3")),
        FakeProcess("powershell.exe", shell("m/1/4"), username="DESKTOP-X\\someone"),
        FakeProcess("powershell.exe", shell("m/1/5"), username=None),
        FakeProcess("powershell.exe", shell("m/1/6"), parent="explorer.exe"),
        FakeProcess("powershell.exe", shell("m/1/7"), parent="OpenConsole.exe"),
        FakeProcess("powershell.exe", shell("m/1/8"), parent=None),
        # A process that vanished or is out of reach is skipped.
        FakeProcess("powershell.exe", psutil.AccessDenied(1)),
        FakeProcess("powershell.exe", psutil.NoSuchProcess(2)),
        FakeProcess("powershell.exe", shell("m/1/9"), parent=psutil.NoSuchProcess(3)),
        FakeProcess(None, shell("m/1/10")),
        # A shell without the daemon's marker statement.
        FakeProcess("powershell.exe", ["powershell", "-NoExit"]),
    )
    terminal = WindowsTerminal(RecordingLauncher(), processes=processes)
    assert terminal.running_markers("m/1/") == {"m/1/0", "m/1/1"}


def test_running_markers_failed_search_raises_oserror() -> None:
    def failing(attrs: list[str]) -> Iterator[Any]:
        raise psutil.AccessDenied()
        yield  # pragma: no cover

    terminal = WindowsTerminal(RecordingLauncher(), processes=failing)
    with pytest.raises(OSError):
        terminal.running_markers("m/1/")


def test_running_markers_without_username_finds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("USERNAME")
    processes = processes_of(FakeProcess("powershell.exe", shell("m/1/0")))
    terminal = WindowsTerminal(RecordingLauncher(), processes=processes)
    assert terminal.running_markers("m/1/") == set()
