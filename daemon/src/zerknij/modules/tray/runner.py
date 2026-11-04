"""The tray icon's background task: follows `health` into the icon and hands the menu's commands
to the desktop shell.

Not a supervisor source (a source must publish a topic): `on_start` creates the task, `on_stop`
cancels it, and a failed icon is retried here after `RETRY_S`.
"""

import asyncio
from collections.abc import Awaitable, Callable

import structlog

from zerknij.contracts.desktop import DesktopShell
from zerknij.core.store import StateStore, Subscription
from zerknij.core.topics import TopicStatus
from zerknij.modules.tray.view import TrayIcons, tray_state
from zerknij.platform.tray import TrayCommand, TrayError, TrayIcon, TrayState

log = structlog.get_logger(__name__)

RETRY_S = 30.0
HEALTH = "health"


class TrayRunner:
    def __init__(
        self,
        *,
        tray: TrayIcon,
        store: StateStore,
        shell: DesktopShell,
        icons: TrayIcons,
        retry_s: float = RETRY_S,
    ) -> None:
        self._tray = tray
        self._store = store
        self._shell = shell
        self._icons = icons
        self._retry_s = retry_s
        self._task: asyncio.Task[None] | None = None
        self._commands: set[asyncio.Task[None]] = set()
        self._shown: TrayState | None = None

    def start(self) -> None:
        """Shows the current `health` and starts the icon (called on the event loop)."""
        subscription = self._store.subscribe()
        self._show_current()
        self._task = asyncio.get_running_loop().create_task(self._main(subscription), name="tray")

    async def stop(self) -> None:
        """Cancels the icon and any running command, and waits for them."""
        task, self._task = self._task, None
        tasks = [*self._commands, *([task] if task is not None else [])]
        for pending in tasks:
            pending.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _show_current(self) -> None:
        state = self._store.get(HEALTH)
        # Only this run's `health`: a restored one (`stale`) is the previous run's.
        health = state.data if state is not None and state.status == TopicStatus.OK else None
        shown = tray_state(health, label=self._shell.source_label, icons=self._icons)
        if shown != self._shown:
            self._shown = shown
            self._tray.show(shown)

    async def _main(self, subscription: Subscription) -> None:
        follow = asyncio.create_task(self._follow(subscription), name="tray-follow")
        try:
            while True:
                try:
                    await self._tray.run(self._on_command)
                except Exception as exc:
                    message = exc.message if isinstance(exc, TrayError) else None
                    log.warning("tray_failed", error=type(exc).__name__, message=message)
                await asyncio.sleep(self._retry_s)
        finally:
            follow.cancel()
            await asyncio.gather(follow, return_exceptions=True)
            subscription.close()

    async def _follow(self, subscription: Subscription) -> None:
        while True:
            batch = await subscription.next_batch()
            if HEALTH in batch:
                self._show_current()

    def _on_command(self, command: TrayCommand) -> None:
        if command is TrayCommand.QUIT:
            try:
                self._shell.quit_until_next_login()
            except Exception as exc:
                log.warning("tray_command_failed", command=str(command), error=type(exc).__name__)
            return
        opener = (
            self._shell.open_display
            if command is TrayCommand.OPEN_DISPLAY
            else self._shell.open_settings
        )
        task = asyncio.get_running_loop().create_task(self._open(command, opener))
        self._commands.add(task)
        task.add_done_callback(self._commands.discard)

    async def _open(self, command: TrayCommand, opener: Callable[[], Awaitable[None]]) -> None:
        """Runs one "Otwórz …" item; a failure is logged and the icon carries on."""
        try:
            await opener()
        except Exception as exc:
            log.warning("tray_command_failed", command=str(command), error=type(exc).__name__)
