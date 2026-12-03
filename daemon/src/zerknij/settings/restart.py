"""The daemon's restart after a panel save (plan S11, note 15).

`ServiceInstaller.restart()` may stop this process before it returns, so the API schedules the
restart only after its response is written, and the restart waits `RESTART_DELAY_S` more for the
response to leave the socket. `"manager"`: the service manager stops and starts the daemon;
`"self"`: the daemon must exit by itself (`request_stop`), and the manager's helper starts it again.

A daemon that is not the service (started by hand, `zerknij run`) restarts itself when it can
(`request_restart`): it stops as on SIGTERM and executes its own command line again.

A save that changes only the `layout` and `carousel` keys needs no restart (`layout_only`, layout
editor spec §6): the API reloads the layout topic instead.
"""

import asyncio
from collections.abc import Callable
from typing import Literal

import structlog

from zerknij.config import Config
from zerknij.platform.service import ServiceError, ServiceInstaller

__all__ = ["RESTART_DELAY_S", "Restarter", "layout_only"]

log = structlog.get_logger()

RESTART_DELAY_S = 0.5


def layout_only(running: Config, saved: Config) -> bool:
    """Whether `saved` differs from the `running` config at most in `layout` and `carousel`.

    Compared with the config the daemon runs with, not with the file before the save: a save that
    also carries a change still waiting for a restart (e.g. from a save in `manual` mode) is not
    layout-only (plan, note 9).
    """
    ignored = {"layout": None, "carousel": None}
    return running.model_copy(update=ignored) == saved.model_copy(update=ignored)


class Restarter:
    """Restarts the daemon through its service when it runs as one (`mode() == "service"`), else by
    itself when it can (`"self"`)."""

    def __init__(
        self,
        service: ServiceInstaller | None,
        *,
        runs_as_service: bool,
        request_stop: Callable[[], None],
        request_restart: Callable[[], None] | None = None,
    ) -> None:
        self._service = service
        self._runs_as_service = runs_as_service
        self._request_stop = request_stop
        self._request_restart = request_restart
        self._task: asyncio.Task[None] | None = None

    def mode(self) -> Literal["service", "self", "manual"]:
        """`service`: the service manager restarts the daemon after a save; `self`: the daemon
        restarts itself; `manual`: the user restarts it."""
        if self._service is not None and self._runs_as_service:
            return "service"
        return "manual" if self._request_restart is None else "self"

    def schedule(self) -> None:
        """Restart after `RESTART_DELAY_S` (once for saves that come while one is pending)."""
        if self.mode() == "manual" or (self._task is not None and not self._task.done()):
            return
        self._task = asyncio.get_running_loop().create_task(self._restart())

    async def close(self) -> None:
        """Cancel a restart that has not started yet (the daemon is stopping anyway)."""
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                # Only the restart's own cancellation ends here; the caller's is passed on.
                current = asyncio.current_task()
                if current is not None and current.cancelling():
                    raise

    async def _restart(self) -> None:
        await asyncio.sleep(RESTART_DELAY_S)
        if self._request_restart is not None and self.mode() == "self":
            log.info("settings_restart", by="reexec")
            self._request_restart()
            return
        service = self._service
        assert service is not None  # mode() == "service"
        try:
            by = await asyncio.to_thread(service.restart)
        except ServiceError as exc:
            log.error("settings_restart_failed", message=exc.message)
            return
        log.info("settings_restart", by=by)
        if by == "self":
            self._request_stop()
