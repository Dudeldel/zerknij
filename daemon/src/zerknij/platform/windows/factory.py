"""The Windows `Platform`: every capability by default, replaceable by field name."""

import sys

assert sys.platform == "win32"

from collections.abc import Callable
from typing import Any

from zerknij.platform.base import Platform
from zerknij.platform.windows.launcher import WindowsLauncher
from zerknij.platform.windows.media import WindowsMediaControl
from zerknij.platform.windows.microphone import WindowsMicrophone
from zerknij.platform.windows.serial import WindowsSerialPorts
from zerknij.platform.windows.service import WindowsServiceInstaller
from zerknij.platform.windows.session_lock import WindowsSessionLock
from zerknij.platform.windows.stats import WindowsSystemStats
from zerknij.platform.windows.terminal import WindowsTerminal
from zerknij.platform.windows.tray import WindowsTray


def build(**overrides: Any) -> Platform:
    """Every Windows capability; `overrides` replace individual ones by field name.

    Defaults are built only when not overridden. Capabilities are filled in by their tasks;
    until then each defaults to `None`, which disables the modules that require it.
    """
    session_lock = _pick(overrides, "session_lock", WindowsSessionLock)
    media = _pick(overrides, "media", WindowsMediaControl)
    microphone = _pick(overrides, "microphone", WindowsMicrophone)
    launcher = _pick(overrides, "launcher", WindowsLauncher)
    # The terminal launches through the launcher in use, also an overridden one.
    terminal = _pick(
        overrides,
        "terminal",
        lambda: None if launcher is None else WindowsTerminal(launcher),
    )
    service = _pick(overrides, "service", WindowsServiceInstaller)
    stats = _pick(overrides, "stats", WindowsSystemStats)
    serial = _pick(overrides, "serial", WindowsSerialPorts)
    notifications = _pick(overrides, "notifications", lambda: None)
    tray = _pick(overrides, "tray", WindowsTray)
    if overrides:
        raise TypeError(f"Unknown platform capabilities: {', '.join(sorted(overrides))}")
    return Platform(
        name="windows",
        session_lock=session_lock,
        media=media,
        microphone=microphone,
        launcher=launcher,
        terminal=terminal,
        service=service,
        stats=stats,
        serial=serial,
        notifications=notifications,
        tray=tray,
    )


def _pick[T](overrides: dict[str, Any], name: str, build: Callable[[], T]) -> T | Any:
    """The override for `name` (removed from `overrides`), otherwise a freshly built default."""
    return overrides.pop(name) if name in overrides else build()
