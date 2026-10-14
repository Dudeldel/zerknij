"""Linux implementation of the platform capabilities."""

from typing import Any

from zerknij.platform.base import Platform
from zerknij.platform.linux.launcher import LinuxLauncher
from zerknij.platform.linux.media import LinuxMediaControl
from zerknij.platform.linux.microphone import LinuxMicrophone
from zerknij.platform.linux.notifications import LinuxNotificationMonitor
from zerknij.platform.linux.serial import LinuxSerialPorts
from zerknij.platform.linux.service import LinuxServiceInstaller
from zerknij.platform.linux.session_lock import LinuxSessionLock
from zerknij.platform.linux.stats import LinuxSystemStats
from zerknij.platform.linux.terminal import LinuxTerminal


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
    # The terminal launches through the launcher in use, also an overridden one.
    launcher = overrides["launcher"] if "launcher" in overrides else LinuxLauncher()
    capabilities: dict[str, Any] = {
        "session_lock": LinuxSessionLock(
            uid=uid,
            system_bus_address=system_bus_address,
            session_bus_address=session_bus_address,
        ),
        "media": LinuxMediaControl(bus_address=session_bus_address),
        "microphone": LinuxMicrophone(),
        "launcher": launcher,
        "terminal": None if launcher is None else LinuxTerminal(launcher, uid=uid),
        "service": LinuxServiceInstaller(),
        "serial": LinuxSerialPorts(),
        "notifications": LinuxNotificationMonitor(bus_address=session_bus_address),
    }
    # Built only when not overridden: the default reads the real `/proc` and `/sys` trees.
    if "stats" not in overrides:
        capabilities["stats"] = LinuxSystemStats()
    return Platform(name="linux", **(capabilities | overrides))
