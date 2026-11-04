"""Tray icon on Windows (`WindowsTray`).

The hidden window and its message loop are real, in the test's own process; the shell calls are a
fake `TrayShell` that records them (no real icon, image or menu), and messages are posted with
`PostMessage` to the tray's own window.
"""

import asyncio
import itertools
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import pywintypes
import structlog
import win32con
import win32gui

from tests.helpers.wait import wait_until
from zerknij.platform import Capability
from zerknij.platform.tray import TrayCommand, TrayError, TrayIcon, TrayState
from zerknij.platform.tray_menu import MENU_OPEN_SETTINGS, MENU_QUIT, MenuItem, menu_items
from zerknij.platform.windows import tray as tray_module
from zerknij.platform.windows import windows_platform
from zerknij.platform.windows.tray import THREAD_NAME, TrayShell, WindowsTray
from zerknij.platform.windows.tray_logic import CALLBACK_MESSAGE, TOOLTIP_MAX, cut_tooltip

pytestmark = pytest.mark.windows_only

WM_MOUSEMOVE = 0x0200
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
OK_ICON = Path("ok.ico")
ERROR_ICON = Path("error.ico")
STARTING = TrayState(OK_ICON, "Zerknij: uruchamianie", ())
FAILING = TrayState(ERROR_ICON, "Zerknij: ekran podłączony, 1 błąd", ("Pogoda: błąd",))

type Menu = Callable[[int, tuple[MenuItem, ...]], int]


def no_choice(hwnd: int, items: tuple[MenuItem, ...]) -> int:
    return 0


class FakeShell:
    """Records every shell call (in order) and the threads they came from."""

    def __init__(
        self,
        *,
        add_results: tuple[bool, ...] = (),
        failed_add_lands: bool = False,
        menu: Menu = no_choice,
    ) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.add_results = list(add_results)
        # A failed add that still adds the icon (a busy Explorer timing out).
        self.failed_add_lands = failed_add_lands
        self.present = False  # whether the icon is in the (fake) notification area
        self.menu = menu
        self.menus: list[tuple[MenuItem, ...]] = []
        self.loaded: dict[int, Path] = {}
        self.destroyed: list[int] = []
        self.threads: set[str] = set()
        self._handles = itertools.count(100)

    def _record(self, *call: Any) -> None:
        self.threads.add(threading.current_thread().name)
        self.calls.append(call)

    def add(self, hwnd: int, icon: int, tip: str) -> bool:
        self._record("add", self.loaded[icon], tip)
        result = self.add_results.pop(0) if self.add_results else True
        self.present = self.present or result or self.failed_add_lands
        return result

    def modify(self, hwnd: int, icon: int, tip: str) -> bool:
        self._record("modify", self.loaded[icon], tip)
        return self.present

    def delete(self, hwnd: int) -> None:
        self._record("delete")
        self.present = False

    def load_icon(self, path: Path) -> int:
        self._record("load_icon", path)
        handle = next(self._handles)
        self.loaded[handle] = path
        return handle

    def destroy_icon(self, handle: int) -> None:
        self._record("destroy_icon", self.loaded[handle])
        self.destroyed.append(handle)

    def show_menu(self, hwnd: int, items: tuple[MenuItem, ...]) -> int:
        self._record("show_menu")
        self.menus.append(items)
        return self.menu(hwnd, items)

    def shell(self) -> TrayShell:
        return TrayShell(
            add=self.add,
            modify=self.modify,
            delete=self.delete,
            load_icon=self.load_icon,
            destroy_icon=self.destroy_icon,
            show_menu=self.show_menu,
        )

    def names(self) -> list[str]:
        return [call[0] for call in self.calls]


class Commands:
    """`on_command` that records commands and the threads it was called on."""

    def __init__(self) -> None:
        self.received: list[TrayCommand] = []
        self.threads: set[int] = set()

    def __call__(self, command: TrayCommand) -> None:
        self.threads.add(threading.get_ident())
        self.received.append(command)


def tray_threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == THREAD_NAME]


@asynccontextmanager
async def running(
    tray: WindowsTray, on_command: Callable[[TrayCommand], None] | None = None
) -> AsyncIterator[asyncio.Task[None]]:
    """`tray.run(on_command)` until its window exists; cancelled at the end."""
    task = asyncio.create_task(tray.run(on_command or Commands()))
    try:
        await wait_until(lambda: tray.hwnd is not None or task.done())
        assert not task.done()
        yield task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def post(tray: WindowsTray, message: int, wparam: int = 0, lparam: int = 0) -> None:
    assert tray.hwnd is not None
    win32gui.PostMessage(tray.hwnd, message, wparam, lparam)


def post_taskbar_created(tray: WindowsTray) -> None:
    post(tray, win32gui.RegisterWindowMessage("TaskbarCreated"))


def test_is_a_tray_icon() -> None:
    tray: TrayIcon = WindowsTray(shell=FakeShell().shell())
    assert tray is not None


async def test_host_problem_is_none() -> None:
    assert await WindowsTray(shell=FakeShell().shell()).host_problem() is None


async def test_run_adds_icon_with_last_state() -> None:
    shell = FakeShell()
    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    tray.show(FAILING)
    async with running(tray):
        await wait_until(lambda: "add" in shell.names())
        await asyncio.sleep(0.05)
        assert shell.calls == [
            ("load_icon", ERROR_ICON),
            ("add", ERROR_ICON, FAILING.tooltip),
        ]
    assert shell.threads == {THREAD_NAME}


async def test_show_before_run() -> None:
    """Without a state the window waits for the first `show`, which adds the icon."""
    shell = FakeShell()
    tray = WindowsTray(shell=shell.shell())
    async with running(tray):
        await asyncio.sleep(0.05)
        assert shell.calls == []
        tray.show(STARTING)
        await wait_until(lambda: "add" in shell.names())
        assert shell.calls == [("load_icon", OK_ICON), ("add", OK_ICON, STARTING.tooltip)]


async def test_show_modifies_icon() -> None:
    shell = FakeShell()
    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    long_tip = "Zerknij: " + "x" * 200
    async with running(tray):
        await wait_until(lambda: "add" in shell.names())
        tray.show(TrayState(ERROR_ICON, long_tip, ("Pogoda: błąd",)))
        await wait_until(lambda: "modify" in shell.names())
        assert shell.calls[-2:] == [
            ("load_icon", ERROR_ICON),
            ("modify", ERROR_ICON, cut_tooltip(long_tip)),
        ]
        assert len(shell.calls[-1][2]) == TOOLTIP_MAX
    assert shell.names().count("add") == 1


async def test_click_shows_menu_and_reports_command() -> None:
    choices = iter([MENU_QUIT, MENU_OPEN_SETTINGS])
    shell = FakeShell(menu=lambda hwnd, items: next(choices))
    commands = Commands()
    tray = WindowsTray(shell=shell.shell())
    tray.show(FAILING)
    async with running(tray, commands):
        await wait_until(lambda: "add" in shell.names())
        post(tray, CALLBACK_MESSAGE, 0, WM_MOUSEMOVE)  # no menu
        post(tray, CALLBACK_MESSAGE, 0, WM_LBUTTONUP)
        await wait_until(lambda: commands.received == [TrayCommand.QUIT])
        post(tray, CALLBACK_MESSAGE, 0, WM_RBUTTONUP)
        await wait_until(lambda: len(commands.received) == 2)
    assert commands.received == [TrayCommand.QUIT, TrayCommand.OPEN_SETTINGS]
    assert shell.menus == [menu_items(FAILING.lines)] * 2
    assert commands.threads == {threading.get_ident()}


async def test_menu_dismissed_reports_nothing() -> None:
    shell = FakeShell()
    commands = Commands()
    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    async with running(tray, commands):
        await wait_until(lambda: "add" in shell.names())
        post(tray, CALLBACK_MESSAGE, 0, WM_LBUTTONUP)
        await wait_until(lambda: "show_menu" in shell.names())
        await asyncio.sleep(0.05)
    assert commands.received == []
    assert shell.menus == [menu_items(())]


async def test_add_failure_retried_on_taskbar_created() -> None:
    shell = FakeShell(add_results=(False, True))
    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    async with running(tray):
        await wait_until(lambda: "add" in shell.names())
        post_taskbar_created(tray)
        await wait_until(lambda: shell.names().count("add") == 2)
        tray.show(FAILING)  # added now, so modified
        await wait_until(lambda: "modify" in shell.names())
    assert shell.names() == [
        "load_icon",
        "add",
        "modify",  # the failed add did not land
        "add",
        "load_icon",
        "modify",
        "delete",
        "destroy_icon",
        "destroy_icon",
    ]


async def test_failed_add_that_landed_counts_as_added() -> None:
    """A busy Explorer times out the add but still adds the icon: the modify that follows
    succeeds, so later states modify it and the stop deletes it."""
    shell = FakeShell(add_results=(False,), failed_add_lands=True)
    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    async with running(tray):
        await wait_until(lambda: "modify" in shell.names())
        tray.show(FAILING)
        await wait_until(lambda: shell.names().count("modify") == 2)
    assert shell.names() == [
        "load_icon",
        "add",
        "modify",
        "load_icon",
        "modify",
        "delete",
        "destroy_icon",
        "destroy_icon",
    ]
    assert not shell.present


async def test_failed_add_is_still_deleted_on_cancel() -> None:
    """The delete after a failed add is harmless when the icon is not there and removes it when
    the add landed unnoticed."""
    shell = FakeShell(add_results=(False,))
    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    async with running(tray):
        await wait_until(lambda: "modify" in shell.names())
    assert shell.names() == ["load_icon", "add", "modify", "delete", "destroy_icon"]


async def test_taskbar_created_readds_icon() -> None:
    """Explorer restarted: the new taskbar knows no icons, so the icon is added, not modified."""
    shell = FakeShell()
    tray = WindowsTray(shell=shell.shell())
    tray.show(FAILING)
    async with running(tray):
        await wait_until(lambda: "add" in shell.names())
        post_taskbar_created(tray)
        await wait_until(lambda: shell.names().count("add") == 2)
        assert shell.calls[-1] == ("add", ERROR_ICON, FAILING.tooltip)
    assert "modify" not in shell.names()


async def test_cancel_deletes_icon_and_stops_thread() -> None:
    shell = FakeShell()
    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    async with running(tray) as task:
        await wait_until(lambda: "add" in shell.names())
        hwnd = tray.hwnd
        assert hwnd is not None
        assert len(tray_threads()) == 1
        start = time.monotonic()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert time.monotonic() - start < 1.0
    assert task.cancelled()
    assert tray_threads() == []
    assert not win32gui.IsWindow(hwnd)
    assert tray.hwnd is None
    assert shell.names()[-2:] == ["delete", "destroy_icon"]
    assert shell.destroyed == list(shell.loaded)


async def test_cancel_during_menu_stops_thread() -> None:
    """The menu's modal loop dispatches the close: the run ends within the stop timeout."""
    entered = threading.Event()

    def modal_menu(hwnd: int, items: tuple[MenuItem, ...]) -> int:
        entered.set()
        deadline = time.monotonic() + 5
        while win32gui.IsWindow(hwnd) and time.monotonic() < deadline:
            win32gui.PumpWaitingMessages()  # may swallow the `WM_QUIT` of the destroyed window
            time.sleep(0.005)
        return 0

    shell = FakeShell(menu=modal_menu)
    commands = Commands()
    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    async with running(tray, commands) as task:
        await wait_until(lambda: "add" in shell.names())
        post(tray, CALLBACK_MESSAGE, 0, WM_LBUTTONUP)
        await wait_until(entered.is_set)
        start = time.monotonic()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert time.monotonic() - start < 1.0
    assert task.cancelled()
    assert tray_threads() == []
    assert "delete" in shell.names()
    assert commands.received == []


async def test_click_during_open_menu_is_ignored() -> None:
    entered = threading.Event()
    release = threading.Event()

    def modal_menu(hwnd: int, items: tuple[MenuItem, ...]) -> int:
        entered.set()
        deadline = time.monotonic() + 5
        while not release.is_set() and time.monotonic() < deadline:
            win32gui.PumpWaitingMessages()  # as the menu's modal loop dispatches
            time.sleep(0.005)
        return 0

    shell = FakeShell(menu=modal_menu)
    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    async with running(tray):
        await wait_until(lambda: "add" in shell.names())
        post(tray, CALLBACK_MESSAGE, 0, WM_LBUTTONUP)
        await wait_until(entered.is_set)
        post(tray, CALLBACK_MESSAGE, 0, WM_RBUTTONUP)
        tray.show(FAILING)  # dispatched after the click: both were handled by the menu's loop
        await wait_until(lambda: "modify" in shell.names())
        release.set()
        await asyncio.sleep(0.05)
    assert shell.names().count("show_menu") == 1


class FakeGui:
    """The win32gui calls of the real menu (`WIN32_SHELL.show_menu`), recorded; no real menu."""

    def __init__(self, *, chosen: int | None, window_gone: bool) -> None:
        self.chosen = chosen  # None: `TrackPopupMenu` raises, as a dismissed menu may
        self.window_gone = window_gone
        self.calls: list[tuple[Any, ...]] = []

    def CreatePopupMenu(self) -> int:
        return 77

    def AppendMenu(self, menu: int, flags: int, item_id: int, label: str) -> None:
        self.calls.append(("AppendMenu", flags, item_id, label))

    def GetCursorPos(self) -> tuple[int, int]:
        return (10, 20)

    def SetForegroundWindow(self, hwnd: int) -> None:
        self.calls.append(("SetForegroundWindow",))

    def TrackPopupMenu(self, *args: Any) -> int:
        self.calls.append(("TrackPopupMenu", *args))
        if self.chosen is None:
            raise pywintypes.error(0, "TrackPopupMenu", "dismissed")
        return self.chosen

    def PostMessage(self, hwnd: int, message: int, wparam: int, lparam: int) -> None:
        self.calls.append(("PostMessage", message))
        if self.window_gone:
            raise pywintypes.error(1400, "PostMessage", "Invalid window handle.")

    def DestroyMenu(self, menu: int) -> None:
        self.calls.append(("DestroyMenu", menu))


def test_win32_menu_items_and_choice(monkeypatch: pytest.MonkeyPatch) -> None:
    gui = FakeGui(chosen=MENU_QUIT, window_gone=False)
    monkeypatch.setattr(tray_module, "_gui", gui)
    assert tray_module.WIN32_SHELL.show_menu(5, menu_items(("A & B",))) == MENU_QUIT
    menu_flags = win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY | win32con.TPM_RIGHTBUTTON
    assert gui.calls == [
        ("AppendMenu", win32con.MF_STRING | win32con.MF_GRAYED, 0, "A && B"),
        ("AppendMenu", win32con.MF_SEPARATOR, 0, ""),
        ("AppendMenu", win32con.MF_STRING, 1001, "Otwórz ekran"),
        ("AppendMenu", win32con.MF_STRING, 1002, "Otwórz ustawienia"),
        ("AppendMenu", win32con.MF_SEPARATOR, 0, ""),
        ("AppendMenu", win32con.MF_STRING, MENU_QUIT, "Zakończ"),
        ("SetForegroundWindow",),
        ("TrackPopupMenu", 77, menu_flags, 10, 20, 0, 5, None),
        ("PostMessage", win32con.WM_NULL),
        ("DestroyMenu", 77),
    ]


def test_win32_menu_dismissed_and_window_destroyed_returns_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dismissed menu may raise in `TrackPopupMenu`, and a window destroyed during the menu
    (`stop`) makes the `WM_NULL` post fail: neither reaches the window procedure."""
    gui = FakeGui(chosen=None, window_gone=True)
    monkeypatch.setattr(tray_module, "_gui", gui)
    assert tray_module.WIN32_SHELL.show_menu(5, menu_items(())) == 0
    assert gui.calls[-2:] == [("PostMessage", win32con.WM_NULL), ("DestroyMenu", 77)]


async def test_show_after_cancel_does_nothing() -> None:
    shell = FakeShell()
    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    async with running(tray):
        await wait_until(lambda: "add" in shell.names())
    calls = list(shell.calls)
    tray.show(FAILING)
    await asyncio.sleep(0.05)
    assert shell.calls == calls


async def test_icons_loaded_once_per_path_and_destroyed() -> None:
    shell = FakeShell()
    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    async with running(tray):
        await wait_until(lambda: "add" in shell.names())
        for index in range(1, 101):
            state = FAILING if index % 2 else STARTING
            tray.show(state)
            # Each state reaches the icon before the next (a burst would show only the latest).
            await wait_until(lambda: shell.names().count("modify") == index)  # noqa: B023
            assert shell.calls[-1] == ("modify", state.icon, state.tooltip)
    assert shell.names().count("load_icon") == 2
    assert sorted(shell.destroyed) == sorted(shell.loaded)


async def test_command_handler_error_is_logged() -> None:
    shell = FakeShell(menu=lambda hwnd, items: MENU_QUIT)
    calls: list[TrayCommand] = []

    def broken(command: TrayCommand) -> None:
        calls.append(command)
        raise RuntimeError("boom")

    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    with structlog.testing.capture_logs() as logs:
        async with running(tray, broken) as task:
            await wait_until(lambda: "add" in shell.names())
            post(tray, CALLBACK_MESSAGE, 0, WM_LBUTTONUP)
            await wait_until(lambda: len(calls) == 1)
            post(tray, CALLBACK_MESSAGE, 0, WM_LBUTTONUP)  # the thread still serves clicks
            await wait_until(lambda: len(calls) == 2)
            assert not task.done()
    failed = [entry for entry in logs if entry["event"] == "tray_command_failed"]
    assert failed[0] == {
        "event": "tray_command_failed",
        "log_level": "warning",
        "command": "quit",
        "error": "RuntimeError",
    }


async def test_thread_failure_raises_tray_error() -> None:
    """An exception on the thread, at the start or in the window procedure, ends `run`."""

    def missing_icon(path: Path) -> int:
        raise OSError("no such icon")

    shell = FakeShell()
    tray = WindowsTray(shell=replace(shell.shell(), load_icon=missing_icon))
    tray.show(STARTING)
    with pytest.raises(TrayError) as excinfo:
        await asyncio.wait_for(tray.run(Commands()), 2)
    assert excinfo.value.message == "Ikona w zasobniku: OSError"
    assert isinstance(excinfo.value.__cause__, OSError)
    assert tray_threads() == []

    def broken_modify(hwnd: int, icon: int, tip: str) -> bool:
        raise ValueError("bad modify")

    shell = FakeShell()
    tray = WindowsTray(shell=replace(shell.shell(), modify=broken_modify))
    tray.show(STARTING)
    task = asyncio.create_task(tray.run(Commands()))
    await wait_until(lambda: "add" in shell.names())
    tray.show(FAILING)  # the window procedure fails; the error does not reach Windows
    with pytest.raises(TrayError) as excinfo:
        await asyncio.wait_for(task, 2)
    assert excinfo.value.message == "Ikona w zasobniku: ValueError"
    assert tray_threads() == []
    assert "delete" in shell.names()


async def test_stray_quit_raises_tray_error() -> None:
    shell = FakeShell()
    tray = WindowsTray(shell=shell.shell())
    tray.show(STARTING)
    task = asyncio.create_task(tray.run(Commands()))
    await wait_until(lambda: "add" in shell.names())
    post(tray, win32con.WM_QUIT)
    with pytest.raises(TrayError) as excinfo:
        await asyncio.wait_for(task, 2)
    assert excinfo.value.message == "Ikona w zasobniku: wątek zakończył się"
    assert tray_threads() == []


async def test_guard_rejects_real_shell(tray_guard: list[str]) -> None:
    tray = WindowsTray()
    tray.show(STARTING)
    with pytest.raises(TrayError) as excinfo:
        await asyncio.wait_for(tray.run(Commands()), 2)
    assert isinstance(excinfo.value.__cause__, pytest.fail.Exception)
    assert tray_guard == ["load_icon"]
    tray_guard.clear()  # the guard error is expected here


def test_factory_builds_tray() -> None:
    platform = windows_platform()
    assert isinstance(platform.tray, WindowsTray)
    assert Capability.TrayIcon in platform.available()
    assert windows_platform(tray=None).tray is None
