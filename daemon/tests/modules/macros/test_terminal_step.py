"""`terminal` step: only the missing tabs in a new window (spec §10.1, decisions 1, 6, 8)."""

import asyncio
import dataclasses
import functools
import shutil
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from structlog.testing import capture_logs

from tests.helpers.config import make_config
from tests.helpers.doctor_lines import line, name
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.fake_proc import add_process, add_tab, add_terminal_server
from tests.helpers.macros import macros_info
from tests.helpers.platform import fake_platform
from tests.helpers.wait import wait_until
from zerknij.app import Daemon
from zerknij.core.actions import ActionError
from zerknij.core.checks import Check
from zerknij.doctor import module_checks
from zerknij.modules.macros import MODULE, steps
from zerknij.modules.macros.config import MacroConfig, TerminalStep, TerminalTab
from zerknij.modules.macros.steps import StepContext, StepsMacro, tab_marker, terminal_executor
from zerknij.platform.launcher import LaunchError
from zerknij.platform.linux.launcher import LinuxLauncher
from zerknij.platform.linux.terminal import LinuxTerminal, terminal_argv
from zerknij.platform.terminal import TerminalTabSpec

pytestmark = pytest.mark.linux_only


class RecordingLauncher(LinuxLauncher):
    """Records `launch` calls; `on_launch` simulates tabs that appear."""

    def __init__(
        self,
        error: LaunchError | None = None,
        on_launch: Callable[[list[str]], None] | None = None,
    ) -> None:
        super().__init__()
        self.calls: list[list[str]] = []
        self.kwargs: list[dict[str, Any]] = []
        self._error = error
        self._on_launch = on_launch

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        self.calls.append(list(argv))
        self.kwargs.append({"env": env, "login_shell": login_shell})
        if self._error is not None:
            raise self._error
        if self._on_launch is not None:
            self._on_launch(list(argv))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    return path


@pytest.fixture
def proc(tmp_path: Path) -> Path:
    root = tmp_path / "proc"
    add_terminal_server(root)
    return root


@pytest.fixture
def quick_confirm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(steps, "TERMINAL_CONFIRM_S", 0.2)
    monkeypatch.setattr(steps, "TERMINAL_POLL_S", 0.02)


def make_step(repo: Path, timeout_s: float | None = None) -> TerminalStep:
    return TerminalStep(
        tabs=[TerminalTab(cwd=repo), TerminalTab(cwd=repo, command="claude")],
        timeout_s=timeout_s,
    )


def tabs_appear(proc: Path, *markers: str) -> Callable[[list[str]], None]:
    def appear(_argv: list[str]) -> None:
        for offset, marker in enumerate(markers):
            add_tab(proc, 500 + offset, marker)

    return appear


def spec(tab: TerminalTab) -> TerminalTabSpec:
    return TerminalTabSpec(cwd=tab.cwd, command=tab.command)


CTX = StepContext(macro_id="startup", index=4, active=lambda: True)


def events(logs: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [entry for entry in logs if entry["event"] == name]


def test_tab_marker() -> None:
    assert tab_marker("startup", 4, 1) == "startup/4/1"


async def test_no_markers_opens_all_tabs(repo: Path, proc: Path) -> None:
    add_tab(proc, 100, "other/4/0")
    launcher = RecordingLauncher(on_launch=tabs_appear(proc, "startup/4/0", "startup/4/1"))
    step = make_step(repo)
    with capture_logs() as logs:
        skipped = await terminal_executor(LinuxTerminal(launcher, proc=proc))(step, CTX)
    assert skipped is False
    assert launcher.calls == [
        terminal_argv([(spec(step.tabs[0]), "startup/4/0"), (spec(step.tabs[1]), "startup/4/1")])
    ]
    assert launcher.kwargs == [{"env": None, "login_shell": False}]
    assert events(logs, "terminal_tabs_unconfirmed") == []


async def test_all_markers_present_skips(repo: Path, proc: Path) -> None:
    add_tab(proc, 100, "startup/4/0", extra=b"A=1\0")
    add_tab(proc, 101, "startup/4/1")
    launcher = RecordingLauncher()
    assert await terminal_executor(LinuxTerminal(launcher, proc=proc))(make_step(repo), CTX) is True
    assert launcher.calls == []


async def test_only_missing_tab_opens_in_new_window(repo: Path, proc: Path) -> None:
    add_tab(proc, 101, "startup/4/1")
    launcher = RecordingLauncher(on_launch=tabs_appear(proc, "startup/4/0"))
    step = make_step(repo)
    assert await terminal_executor(LinuxTerminal(launcher, proc=proc))(step, CTX) is False
    assert launcher.calls == [terminal_argv([(spec(step.tabs[0]), "startup/4/0")])]
    assert launcher.calls[0][:2] == ["gnome-terminal", "--window"]


async def test_markers_of_other_step_do_not_count(repo: Path, proc: Path) -> None:
    add_tab(proc, 100, "startup/3/0")
    add_tab(proc, 101, "startup/40/1")
    launcher = RecordingLauncher(on_launch=tabs_appear(proc, "startup/4/0", "startup/4/1"))
    step = make_step(repo)
    assert await terminal_executor(LinuxTerminal(launcher, proc=proc))(step, CTX) is False
    assert launcher.calls == [
        terminal_argv([(spec(step.tabs[0]), "startup/4/0"), (spec(step.tabs[1]), "startup/4/1")])
    ]


async def test_program_that_outlived_tab_does_not_block(repo: Path, proc: Path) -> None:
    """Decision 6: `claude` from a closed tab (parent `systemd`) does not replace the tab."""
    add_tab(proc, 100, "startup/4/0")
    add_process(proc, 60, b"", ppid=1, comm="systemd")
    add_process(proc, 101, b"ZERKNIJ_TAB=startup/4/1\0", ppid=60, comm="claude")
    launcher = RecordingLauncher(on_launch=tabs_appear(proc, "startup/4/1"))
    step = make_step(repo)
    assert await terminal_executor(LinuxTerminal(launcher, proc=proc))(step, CTX) is False
    assert launcher.calls == [terminal_argv([(spec(step.tabs[1]), "startup/4/1")])]


async def test_missing_cwd_fails_before_launch(repo: Path, proc: Path) -> None:
    launcher = RecordingLauncher()
    step = TerminalStep(
        tabs=[TerminalTab(cwd=repo), TerminalTab(cwd=Path("/nie/ma/ds"), command="claude")]
    )
    with pytest.raises(ActionError) as caught:
        await terminal_executor(LinuxTerminal(launcher, proc=proc))(step, CTX)
    assert (caught.value.code, caught.value.message) == (
        "failed",
        "terminal: brak katalogu /nie/ma/ds",
    )
    assert launcher.calls == []


async def test_cwd_that_is_file_fails(tmp_path: Path, proc: Path) -> None:
    path = tmp_path / "plik"
    path.write_text("x", encoding="utf-8")
    launcher = RecordingLauncher()
    with pytest.raises(ActionError) as caught:
        await terminal_executor(LinuxTerminal(launcher, proc=proc))(
            TerminalStep(tabs=[TerminalTab(cwd=path)]), CTX
        )
    assert caught.value.message == f"terminal: brak katalogu {path}"
    assert launcher.calls == []


async def test_launch_error_is_failed(repo: Path, proc: Path) -> None:
    launcher = RecordingLauncher(LaunchError("Program gnome-terminal zakończył się kodem 1"))
    with pytest.raises(ActionError) as caught:
        await terminal_executor(LinuxTerminal(launcher, proc=proc))(make_step(repo), CTX)
    assert (caught.value.code, caught.value.message) == (
        "failed",
        "Program gnome-terminal zakończył się kodem 1",
    )


async def test_environ_never_logged(repo: Path, proc: Path, quick_confirm: None) -> None:
    add_tab(proc, 100, "startup/4/1", extra=b"SEKRET=1\0")
    add_process(proc, 101, b"SEKRET=1\0HASLO=SEKRET\0")
    launcher = RecordingLauncher()
    with capture_logs() as logs:
        assert (
            await terminal_executor(LinuxTerminal(launcher, proc=proc))(make_step(repo), CTX)
            is False
        )
    assert "SEKRET" not in repr(logs)
    assert events(logs, "terminal_tabs") == [
        {
            "event": "terminal_tabs",
            "log_level": "info",
            "macro": "startup",
            "index": 4,
            "tabs": 2,
            "missing": 1,
        }
    ]


# --- decision 8: waiting for markers of new tabs ---


async def test_waits_for_tabs_appearing_later(repo: Path, proc: Path) -> None:
    def later(_argv: list[str]) -> None:
        loop = asyncio.get_running_loop()
        loop.call_later(0.3, add_tab, proc, 600, "startup/4/0")
        loop.call_later(0.5, add_tab, proc, 601, "startup/4/1")

    launcher = RecordingLauncher(on_launch=later)
    started = time.monotonic()
    with capture_logs() as logs:
        assert (
            await terminal_executor(LinuxTerminal(launcher, proc=proc))(make_step(repo), CTX)
            is False
        )
    elapsed = time.monotonic() - started
    assert 0.45 <= elapsed < 2.0
    assert events(logs, "terminal_tabs_unconfirmed") == []


async def test_unconfirmed_tabs_warn_and_return_false(
    repo: Path, proc: Path, quick_confirm: None
) -> None:
    launcher = RecordingLauncher(on_launch=tabs_appear(proc, "startup/4/0"))
    with capture_logs() as logs:
        assert (
            await terminal_executor(LinuxTerminal(launcher, proc=proc))(make_step(repo), CTX)
            is False
        )
    assert events(logs, "terminal_tabs_unconfirmed") == [
        {
            "event": "terminal_tabs_unconfirmed",
            "log_level": "warning",
            "macro": "startup",
            "index": 4,
            "missing": 1,
        }
    ]


async def test_confirmation_limited_by_half_of_step_timeout(repo: Path, proc: Path) -> None:
    """`timeout_s: 1`: waiting at most 0.5 s, so the step ends without `timeout`."""
    launcher = RecordingLauncher()
    macro = StepsMacro(
        "startup",
        "Start",
        [make_step(repo, timeout_s=1)],
        {"terminal": terminal_executor(LinuxTerminal(launcher, proc=proc))},
        active=lambda: True,
    )
    started = time.monotonic()
    with capture_logs() as logs:
        outcome = await macro.run()
    elapsed = time.monotonic() - started
    assert outcome.result == {
        "ok": True,
        "steps": [{"index": 0, "ok": True, "skipped": False, "error": None}],
    }
    assert 0.45 <= elapsed < 0.95
    assert len(events(logs, "terminal_tabs_unconfirmed")) == 1


async def test_scan_error_while_confirming_is_logged(
    repo: Path, proc: Path, quick_confirm: None
) -> None:
    def remove_proc(_argv: list[str]) -> None:
        shutil.rmtree(proc)

    launcher = RecordingLauncher(on_launch=remove_proc)
    with capture_logs() as logs:
        assert (
            await terminal_executor(LinuxTerminal(launcher, proc=proc))(make_step(repo), CTX)
            is False
        )
    assert events(logs, "terminal_tabs_check_failed") == [
        {
            "event": "terminal_tabs_check_failed",
            "log_level": "warning",
            "macro": "startup",
            "index": 4,
            "error": "FileNotFoundError",
        }
    ]


async def test_cancel_while_confirming_propagates(repo: Path, proc: Path) -> None:
    launched = asyncio.Event()
    launcher = RecordingLauncher(on_launch=lambda _argv: launched.set())
    task = asyncio.create_task(
        terminal_executor(LinuxTerminal(launcher, proc=proc))(make_step(repo), CTX)
    )
    await asyncio.wait_for(launched.wait(), 1)
    await asyncio.sleep(0.15)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_outer_timeout_while_confirming_propagates(repo: Path, proc: Path) -> None:
    """The step limit (`asyncio.timeout` in `StepsMacro`) does not turn into `False`."""
    launcher = RecordingLauncher()
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.15):
            await terminal_executor(LinuxTerminal(launcher, proc=proc))(make_step(repo), CTX)
    assert len(launcher.calls) == 1


async def test_steps_macro_reports_skip_and_failure(repo: Path, proc: Path) -> None:
    add_tab(proc, 100, "startup/0/0")
    launcher = RecordingLauncher()
    macro = StepsMacro(
        "startup",
        "Start",
        [
            TerminalStep(tabs=[TerminalTab(cwd=repo)]),
            TerminalStep(tabs=[TerminalTab(cwd=Path("/nie/ma/ds"))]),
        ],
        {"terminal": terminal_executor(LinuxTerminal(launcher, proc=proc))},
        active=lambda: True,
    )
    outcome = await macro.run()
    assert outcome.result == {
        "ok": False,
        "steps": [
            {"index": 0, "ok": True, "skipped": True, "error": None},
            {
                "index": 1,
                "ok": False,
                "skipped": False,
                "error": {"code": "failed", "message": "terminal: brak katalogu /nie/ma/ds"},
            },
        ],
    }
    assert launcher.calls == []


def terminal_macro(cwd: Path) -> MacroConfig:
    return MacroConfig.model_validate(
        {"id": "startup", "label": "Start", "steps": [{"terminal": {"tabs": [{"cwd": str(cwd)}]}}]}
    )


async def macro_lines(daemon: Daemon) -> list[Check]:
    return [result for check in daemon.module("macros").checks for result in await check()]


async def test_daemon_registers_terminal_executor(tmp_path: Path) -> None:
    from tests.test_app import NO_BUS, make_daemon

    daemon = make_daemon(NO_BUS, tmp_path / "state.db", macros=[terminal_macro(tmp_path)])
    try:
        (macro_line, _favorites) = await macro_lines(daemon)
        assert name(macro_line) == "makro startup"
        assert "terminal: niedostępny" not in line(macro_line)
    finally:
        await daemon.stop()


async def test_daemon_without_terminal_has_no_terminal_step(
    private_bus: str, tmp_path: Path
) -> None:
    """Without the capability a `terminal` step fails like any step without an executor, and
    `doctor` reports the macro.
    """
    from tests.test_app import make_daemon, private_bus_platform, session_active

    desktop = await export_desktop(private_bus)
    platform = dataclasses.replace(private_bus_platform(private_bus), terminal=None)
    daemon = make_daemon(
        private_bus, tmp_path / "state.db", platform=platform, macros=[terminal_macro(tmp_path)]
    )
    await daemon.start()
    try:
        (macro_line, _favorites) = await macro_lines(daemon)
        assert line(macro_line) == "✘ makro startup: terminal: niedostępny"
        await wait_until(functools.partial(session_active, daemon), timeout=3)
        result = await daemon.registry.invoke("macro.run", {"id": "startup"}, active=True)
        unavailable = {"code": "failed", "message": "terminal: krok niedostępny"}
        assert result == {
            "ok": False,
            "steps": [{"index": 0, "ok": False, "skipped": False, "error": unavailable}],
        }
        (entry, _settings) = macros_info(daemon)
        assert entry["last_run"]["error"] == unavailable
    finally:
        await daemon.stop()
        desktop.bus.disconnect()


async def test_module_without_terminal_and_launcher_reports_the_steps() -> None:
    """On a platform without `Terminal` and `AppLauncher` the module still runs; `doctor`
    names each step kind without an executor.
    """
    config = make_config(
        macros=[
            MacroConfig.model_validate(
                {
                    "id": "startup",
                    "label": "Start",
                    "steps": [
                        {"launch": {"argv": ["spotify"]}},
                        {"terminal": {"tabs": [{"cwd": "/tmp"}]}},
                        {"wait": {"seconds": 1}},
                    ],
                }
            )
        ]
    )
    regular, _ = await module_checks(config, None, fake_platform(), (MODULE,))
    assert line(regular[0]) == "✘ makro startup: launch: niedostępny; terminal: niedostępny"
