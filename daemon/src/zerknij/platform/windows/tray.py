"""Tray icon on Windows: `Shell_NotifyIcon` from a hidden top-level window on a thread of its own.

Each `run` starts a thread that registers a window class of its own, creates a hidden top-level
window (never shown; a message-only window would miss the broadcast `TaskbarCreated`) and runs its
message loop. The thread adds the icon with the latest state, modifies it on every `show`
(`STATE_MESSAGE`), shows the menu on a click (`CALLBACK_MESSAGE`) and adds the icon again on
`TaskbarCreated` (the taskbar appeared after a failed add, or Explorer restarted). A chosen command
goes to the event loop. Cancelling `run` closes the window: the icon is deleted, the window
destroyed, the loop ended.

Every pywin32 call that touches the shell (the icon, its image, the menu) goes through a
`TrayShell`, so tests pass fakes and no real icon appears; the window and its message loop are
real. The window procedure never raises into Windows: a failing handler ends the thread, and
`run` raises `TrayError`.
"""

import sys

assert sys.platform == "win32"

import asyncio
import itertools
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pywintypes
import structlog
import win32api
import win32con
import win32gui

from zerknij.platform.tray import TrayCommand, TrayError, TrayState
from zerknij.platform.tray_menu import MenuItem, command_for, menu_items
from zerknij.platform.windows.tray_logic import (
    CALLBACK_MESSAGE,
    ICON_ID,
    STATE_MESSAGE,
    cut_tooltip,
    opens_menu,
)

log = structlog.get_logger(__name__)

THREAD_NAME = "zerknij-tray"
STOP_TIMEOUT_S = 1.0
ERROR_PREFIX = "Ikona w zasobniku"
# `run` raises this (after the prefix) when the thread ended without an exception.
THREAD_ENDED = "wątek zakończył się"
TASKBAR_CREATED = "TaskbarCreated"
_CLASS_PREFIX = "ZerknijTray"
# Every window gets its own class, so a thread that did not stop in time does not block a restart.
_class_ids = itertools.count()


@dataclass(frozen=True)
class TrayShell:
    """The shell calls of the tray icon; `WIN32_SHELL` is the real one, tests pass fakes.

    All of them run on the tray's thread. `add` and `modify` report failure with False (no
    taskbar yet, Explorer gone), the others raise.
    """

    add: Callable[[int, int, str], bool]
    """`add(hwnd, icon, tip)`: adds the icon (`NIM_ADD`)."""
    modify: Callable[[int, int, str], bool]
    """`modify(hwnd, icon, tip)`: changes the image and the tooltip (`NIM_MODIFY`)."""
    delete: Callable[[int], None]
    """`delete(hwnd)`: removes the icon (`NIM_DELETE`); never raises."""
    load_icon: Callable[[Path], int]
    """`load_icon(path)`: the small icon image from an `.ico` file, a handle."""
    destroy_icon: Callable[[int], None]
    """`destroy_icon(handle)`: frees a handle from `load_icon`."""
    show_menu: Callable[[int, tuple[MenuItem, ...]], int]
    """`show_menu(hwnd, items)`: the popup menu at the cursor; the chosen id, 0 for none."""


# The stub's signatures of the notify and menu calls do not match pywin32 (a tuple for
# `NOTIFYICONDATA`, `AppendMenu` and `DestroyMenu` without parameters, a required rectangle for
# `TrackPopupMenu`), so the shell functions call them untyped.
_gui: Any = win32gui


def _notify_data(hwnd: int, icon: int, tip: str) -> tuple[Any, ...]:
    flags = _gui.NIF_MESSAGE | _gui.NIF_ICON | _gui.NIF_TIP
    return (hwnd, ICON_ID, flags, CALLBACK_MESSAGE, icon, tip)


def _win32_add(hwnd: int, icon: int, tip: str) -> bool:
    try:
        _gui.Shell_NotifyIcon(_gui.NIM_ADD, _notify_data(hwnd, icon, tip))
    except pywintypes.error:
        return False
    return True


def _win32_modify(hwnd: int, icon: int, tip: str) -> bool:
    try:
        _gui.Shell_NotifyIcon(_gui.NIM_MODIFY, _notify_data(hwnd, icon, tip))
    except pywintypes.error:
        return False
    return True


def _win32_delete(hwnd: int) -> None:
    try:
        _gui.Shell_NotifyIcon(_gui.NIM_DELETE, (hwnd, ICON_ID))
    except pywintypes.error:
        pass  # already gone (Explorer restarted and the icon was not added again)


def _win32_load_icon(path: Path) -> int:
    width = win32api.GetSystemMetrics(win32con.SM_CXSMICON)
    height = win32api.GetSystemMetrics(win32con.SM_CYSMICON)
    handle = _gui.LoadImage(
        0, str(path), win32con.IMAGE_ICON, width, height, win32con.LR_LOADFROMFILE
    )
    return int(handle)


def _win32_destroy_icon(handle: int) -> None:
    _gui.DestroyIcon(handle)


def _win32_show_menu(hwnd: int, items: tuple[MenuItem, ...]) -> int:
    menu = _gui.CreatePopupMenu()
    try:
        for item in items:
            if item.kind == "separator":
                _gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
                continue
            label = item.label.replace("&", "&&")  # no mnemonics from status texts
            if item.kind == "status":
                _gui.AppendMenu(menu, win32con.MF_STRING | win32con.MF_GRAYED, 0, label)
            else:
                _gui.AppendMenu(menu, win32con.MF_STRING, item.id, label)
        x, y = _gui.GetCursorPos()
        # The menu closes on a click outside only when its window is in the foreground.
        try:
            _gui.SetForegroundWindow(hwnd)
        except pywintypes.error:
            pass  # the menu still opens
        flags = win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY | win32con.TPM_RIGHTBUTTON
        try:
            chosen = _gui.TrackPopupMenu(menu, flags, x, y, 0, hwnd, None)
        except pywintypes.error:
            chosen = 0  # dismissed: with `TPM_RETURNCMD` pywin32 may report the 0 as an error
        # The documented fix for a menu that does not close on the next click.
        try:
            _gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)
        except pywintypes.error:
            pass  # the window was destroyed during the menu (`stop`)
        return int(chosen or 0)
    finally:
        _gui.DestroyMenu(menu)


WIN32_SHELL = TrayShell(
    add=_win32_add,
    modify=_win32_modify,
    delete=_win32_delete,
    load_icon=_win32_load_icon,
    destroy_icon=_win32_destroy_icon,
    show_menu=_win32_show_menu,
)


class _TrayThread:
    """One run's hidden window, its icon and its message loop, on a thread of its own.

    Commands reach the event loop through `call_soon_threadsafe`, and `on_command` only while the
    run is active, so nothing arrives after `run` has ended.
    """

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        shell: TrayShell,
        latest: Callable[[], TrayState | None],
        on_command: Callable[[TrayCommand], None],
    ) -> None:
        self._loop = loop
        self._shell = shell
        self._latest = latest
        self._on_command = on_command
        self._mutex = threading.Lock()
        self._hwnd: int | None = None
        self._stopping = False
        # Tray thread only:
        self._taskbar_created = 0
        self._added = False
        self._add_attempted = False  # an add may land although it reported failure
        self._destroyed = False
        self._menu_open = False
        self._icons: dict[Path, int] = {}
        self._error: BaseException | None = None
        self._active = True  # loop thread only
        self.done: asyncio.Future[BaseException | None] = loop.create_future()
        self._thread = threading.Thread(target=self._main, name=THREAD_NAME, daemon=True)

    @property
    def hwnd(self) -> int | None:
        with self._mutex:
            return self._hwnd

    def start(self) -> None:
        self._thread.start()

    def deactivate(self) -> None:
        """From now on no command from this thread reaches `on_command` (loop thread)."""
        self._active = False

    def notify(self) -> None:
        """Tells the thread that a new state waits (`STATE_MESSAGE`); a no-op once stopping.

        Before the window exists nothing is posted: the thread shows the latest state right after
        creating it.
        """
        with self._mutex:
            hwnd = None if self._stopping else self._hwnd
        if hwnd is None:
            return
        try:
            win32gui.PostMessage(hwnd, STATE_MESSAGE, 0, 0)
        except pywintypes.error:
            pass  # the window is being destroyed; the thread is ending

    async def stop(self, timeout_s: float) -> None:
        """Closes the menu and the window and waits for the thread to end within `timeout_s`."""
        with self._mutex:
            self._stopping = True
            hwnd = self._hwnd
        if hwnd is not None:
            try:
                # The menu's modal loop dispatches these: the first ends an open menu.
                win32gui.PostMessage(hwnd, win32con.WM_CANCELMODE, 0, 0)
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            except pywintypes.error:
                pass  # the window is already being destroyed; the thread is ending
        done, _ = await asyncio.wait({self.done}, timeout=timeout_s)
        if not done:
            log.warning("tray_stop_timeout", timeout_s=timeout_s)
            return
        self.join(timeout_s)

    def join(self, timeout_s: float) -> None:
        """Waits for the thread to return after it reported its end (`done`)."""
        self._thread.join(timeout_s)

    def _main(self) -> None:
        error: BaseException | None = None
        try:
            self._serve()
        except BaseException as exc:  # handed to `run`, which raises
            error = exc
        if error is None:
            error = self._error
        try:
            self._loop.call_soon_threadsafe(self._finish, error)
        except RuntimeError:
            pass  # the event loop is closed: nobody waits any more

    def _serve(self) -> None:
        hinstance = win32api.GetModuleHandle(None)
        self._taskbar_created = win32gui.RegisterWindowMessage(TASKBAR_CREATED)
        # The stub marks the fields read-only; pywin32 sets them.
        window_class: Any = win32gui.WNDCLASS()
        window_class.lpszClassName = f"{_CLASS_PREFIX}{next(_class_ids)}"
        window_class.lpfnWndProc = self._window_proc
        window_class.hInstance = hinstance
        atom = win32gui.RegisterClass(window_class)
        try:
            hwnd = int(
                win32gui.CreateWindowEx(
                    0,
                    window_class.lpszClassName,
                    "",
                    win32con.WS_OVERLAPPED,  # top-level and never shown
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                    hinstance,
                    None,
                )
            )
            try:
                with self._mutex:
                    self._hwnd = hwnd
                    stopping = self._stopping
                if stopping:  # cancelled before the window existed
                    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
                else:
                    self._refresh(hwnd)
                win32gui.PumpMessages()
            finally:
                with self._mutex:
                    self._hwnd = None
                if win32gui.IsWindow(hwnd):
                    win32gui.DestroyWindow(hwnd)  # its WM_DESTROY deletes the icon
        finally:
            try:
                self._destroy_icons()
            finally:
                win32gui.UnregisterClass(atom, hinstance)

    def _window_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        """Never raises into Windows: a failing handler ends the thread (and `run` raises)."""
        try:
            return self._handle(hwnd, msg, wparam, lparam)
        except BaseException as exc:
            if self._error is None:
                self._error = exc
            try:
                win32gui.PostQuitMessage(0)
            except BaseException:
                pass  # nothing more to do from inside the window procedure
            return 0

    def _handle(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == STATE_MESSAGE:
            self._refresh(hwnd)
            return 0
        if msg == CALLBACK_MESSAGE:
            if opens_menu(lparam) and not self._menu_open:  # a click during the menu: ignored
                self._menu(hwnd)
            return 0
        if msg == self._taskbar_created and self._taskbar_created:
            self._added = False  # a new taskbar knows no icons
            self._refresh(hwnd)
            return 0
        if msg == win32con.WM_DESTROY:
            self._destroyed = True
            if self._add_attempted:  # also after a failed add, which may have landed
                self._added = False
                self._shell.delete(hwnd)
            win32gui.PostQuitMessage(0)
            return 0
        return int(win32gui.DefWindowProc(hwnd, msg, wparam, lparam))

    def _refresh(self, hwnd: int) -> None:
        """Shows the latest state: modifies the icon, or adds it when it is not there."""
        if self._destroyed:
            return
        state = self._latest()
        if state is None:
            return  # nothing to show yet: the first `show` posts `STATE_MESSAGE`
        icon = self._icon(state.icon)
        tip = cut_tooltip(state.tooltip)
        if self._added:
            if not self._shell.modify(hwnd, icon, tip):
                log.warning("tray_modify_failed")
            return
        self._add_attempted = True
        if self._shell.add(hwnd, icon, tip):
            self._added = True
            log.info("tray_icon_added")
        elif self._shell.modify(hwnd, icon, tip):
            # A busy Explorer (right after login) may time out the add and still add the icon.
            self._added = True
            log.info("tray_icon_added", after_failed_add=True)
        else:
            # No taskbar yet (right after login): `TaskbarCreated` adds it.
            log.warning("tray_add_failed")

    def _icon(self, path: Path) -> int:
        """The icon handle for `path`, loaded once per path and run."""
        handle = self._icons.get(path)
        if handle is None:
            handle = self._shell.load_icon(path)
            self._icons[path] = handle
        return handle

    def _destroy_icons(self) -> None:
        icons, self._icons = self._icons, {}
        for handle in icons.values():
            try:
                self._shell.destroy_icon(handle)
            except Exception as exc:
                log.warning("tray_icon_destroy_failed", error=type(exc).__name__)

    def _menu(self, hwnd: int) -> None:
        state = self._latest()
        lines = state.lines if state is not None else ()
        # A modal loop: messages (also `WM_CLOSE` from `stop`) are dispatched while it is open.
        self._menu_open = True
        try:
            chosen = self._shell.show_menu(hwnd, menu_items(lines))
        finally:
            self._menu_open = False
        if self._destroyed:
            # The window was destroyed during the menu; make sure the outer loop ends too (a
            # menu loop that swallowed `WM_QUIT` would leave it running).
            win32gui.PostQuitMessage(0)
            return
        command = command_for(chosen)
        if command is not None:
            self._post(command)

    def _post(self, command: TrayCommand) -> None:
        try:
            self._loop.call_soon_threadsafe(self._deliver, command)
        except RuntimeError:
            pass  # the event loop is closed: the daemon is stopping

    def _deliver(self, command: TrayCommand) -> None:
        if not self._active:
            return
        try:
            self._on_command(command)
        except Exception as exc:
            log.warning("tray_command_failed", command=str(command), error=type(exc).__name__)

    def _finish(self, error: BaseException | None) -> None:
        if not self.done.done():
            self.done.set_result(error)


class WindowsTray:
    """`TrayIcon` through `Shell_NotifyIcon` from a hidden window on a thread of its own."""

    def __init__(
        self, *, shell: TrayShell = WIN32_SHELL, stop_timeout_s: float = STOP_TIMEOUT_S
    ) -> None:
        self._shell = shell
        self._stop_timeout_s = stop_timeout_s
        self._mutex = threading.Lock()
        self._state: TrayState | None = None
        self._thread: _TrayThread | None = None

    @property
    def hwnd(self) -> int | None:
        """The hidden window while the thread runs."""
        with self._mutex:
            thread = self._thread
        return thread.hwnd if thread is not None else None

    def show(self, state: TrayState) -> None:
        with self._mutex:
            self._state = state
            thread = self._thread
        if thread is not None:
            thread.notify()

    def _latest(self) -> TrayState | None:
        with self._mutex:
            return self._state

    async def host_problem(self) -> str | None:
        """The notification area is part of the Windows shell: always somewhere to go."""
        return None

    async def run(self, on_command: Callable[[TrayCommand], None]) -> None:
        thread = _TrayThread(asyncio.get_running_loop(), self._shell, self._latest, on_command)
        with self._mutex:
            self._thread = thread
        thread.start()
        try:
            error = await asyncio.shield(thread.done)
        finally:
            thread.deactivate()
            with self._mutex:
                self._thread = None
            if not thread.done.done():  # cancelled
                await thread.stop(self._stop_timeout_s)
        # The thread ended on its own (an error or a stray `WM_QUIT`): no thread of this run
        # outlives `run`.
        thread.join(self._stop_timeout_s)
        reason = type(error).__name__ if error is not None else THREAD_ENDED
        log.warning("tray_thread_failed", error=reason)
        raise TrayError(f"{ERROR_PREFIX}: {reason}") from error
