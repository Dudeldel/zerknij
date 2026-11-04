"""The daemon's `DesktopShell` (`contracts.desktop`): opening the display and the panel with what
only the daemon holds (the API token, the panel's login codes), quitting until the next login, and
the names of sources for people.
"""

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import structlog

from zerknij import quit_marker, ui_launch
from zerknij.actions.settings import open_settings_panel
from zerknij.config import Config
from zerknij.contracts.desktop import DesktopError
from zerknij.core.actions import ActionError
from zerknij.core.modules import Module
from zerknij.platform import login
from zerknij.platform.launcher import AppLauncher, LaunchError
from zerknij.settings.access import LoginCodes

log = structlog.get_logger(__name__)

NO_LAUNCHER_MESSAGE = "Brak AppLauncher na tej platformie"
CORE_LABELS: Mapping[str, str] = {"session": "Sesja", "clock": "Zegar"}


def source_labels(modules: Sequence[Module[Any, Any]]) -> dict[str, str]:
    """Topic → the owning module's name; "name (topic)" when the module has several topics. The
    core's `session` and `clock` have their own names."""
    labels = dict(CORE_LABELS)
    for module in modules:
        several = len(module.topics) > 1
        for topic in module.topics:
            labels[topic.name] = f"{module.name} ({topic.name})" if several else module.name
    return labels


class DaemonDesktopShell:
    def __init__(
        self,
        *,
        config: Config,
        token: str,
        launcher: AppLauncher | None,
        codes: LoginCodes,
        request_stop: Callable[[], None],
        state_dir: Path,
        labels: Mapping[str, str],
        current_login: Callable[[], str | None] = login.current_login,
    ) -> None:
        self._config = config
        self._token = token
        self._launcher = launcher
        self._codes = codes
        self._request_stop = request_stop
        self._state_dir = state_dir
        self._labels = dict(labels)
        self._current_login = current_login

    async def open_display(self) -> None:
        if self._launcher is None:
            raise DesktopError(NO_LAUNCHER_MESSAGE)
        try:
            await ui_launch.open_ui(self._config, self._token, launcher=self._launcher)
        except (ui_launch.UiLaunchError, LaunchError) as exc:
            raise DesktopError(str(exc)) from exc

    async def open_settings(self) -> None:
        try:
            await open_settings_panel(self._config, self._codes, self._launcher)
        except ActionError as exc:
            raise DesktopError(exc.message) from exc

    def quit_until_next_login(self) -> None:
        current = self._current_login()
        if current is not None:
            try:
                quit_marker.write(self._state_dir, current)
            except OSError as exc:
                # The stop goes on: without the marker the daemon only comes back sooner.
                log.warning("quit_marker_failed", error=type(exc).__name__, errno=exc.errno)
        log.info("quit_requested")
        self._request_stop()

    def source_label(self, topic: str) -> str:
        return self._labels.get(topic, topic)
