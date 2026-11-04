"""Linux implementation of the platform capabilities."""

import sys

assert sys.platform == "linux"

from collections.abc import Callable
from typing import Any

from zerknij.platform.base import Platform
from zerknij.platform.launcher import AppLauncher
from zerknij.platform.linux.launcher import LinuxLauncher
from zerknij.platform.linux.media import LinuxMediaControl
from zerknij.platform.linux.microphone import LinuxMicrophone
from zerknij.platform.linux.notifications import LinuxNotificationMonitor
from zerknij.platform.linux.serial import LinuxSerialPorts
from zerknij.platform.linux.service import LinuxServiceInstaller
from zerknij.platform.linux.session_lock import LinuxSessionLock
from zerknij.platform.linux.stats import LinuxSystemStats
from zerknij.platform.linux.terminal import LinuxTerminal
from zerknij.platform.linux.tray import LinuxTray
from zerknij.platform.media import MediaControl
from zerknij.platform.microphone import Microphone
from zerknij.platform.notifications import NotificationMonitor
from zerknij.platform.serial import SerialPorts
from zerknij.platform.service import ServiceInstaller
from zerknij.platform.session_lock import SessionLock
from zerknij.platform.stats import SystemStats
from zerknij.platform.terminal import Terminal
from zerknij.platform.tray import TrayIcon


def linux_platform(
    *,
    uid: int | None = None,
    system_bus_address: str | None = None,
    session_bus_address: str | None = None,
    **overrides: Any,
) -> Platform:
    """Every Linux capability; `overrides` replace individual ones by field name.

    `uid` and the bus addresses are test seams (`None`: the current user, the buses from the
    environment).
    """
    # Defaults are built only when not overridden (e.g. the stats default reads the real `/proc`
    # and `/sys` trees). The annotations make mypy check every Linux class against its Protocol.
    session_lock: SessionLock | None = _pick(
        overrides,
        "session_lock",
        lambda: LinuxSessionLock(
            uid=uid,
            system_bus_address=system_bus_address,
            session_bus_address=session_bus_address,
        ),
    )
    media: MediaControl | None = _pick(
        overrides, "media", lambda: LinuxMediaControl(bus_address=session_bus_address)
    )
    microphone: Microphone | None = _pick(overrides, "microphone", LinuxMicrophone)
    launcher: AppLauncher | None = _pick(overrides, "launcher", LinuxLauncher)
    # The terminal launches through the launcher in use, also an overridden one.
    terminal: Terminal | None = _pick(
        overrides,
        "terminal",
        lambda: None if launcher is None else LinuxTerminal(launcher, uid=uid),
    )
    service: ServiceInstaller | None = _pick(overrides, "service", LinuxServiceInstaller)
    stats: SystemStats | None = _pick(overrides, "stats", LinuxSystemStats)
    serial: SerialPorts | None = _pick(overrides, "serial", LinuxSerialPorts)
    notifications: NotificationMonitor | None = _pick(
        overrides,
        "notifications",
        lambda: LinuxNotificationMonitor(bus_address=session_bus_address),
    )
    tray: TrayIcon | None = _pick(
        overrides, "tray", lambda: LinuxTray(bus_address=session_bus_address)
    )
    if overrides:
        raise TypeError(f"Unknown platform capabilities: {', '.join(sorted(overrides))}")
    return Platform(
        name="linux",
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
