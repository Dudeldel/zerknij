"""Linux implementation of the platform capabilities."""

from typing import Any

from zerknij.platform.base import Platform
from zerknij.platform.linux.launcher import LinuxLauncher
from zerknij.platform.linux.media import LinuxMediaControl
from zerknij.platform.linux.microphone import LinuxMicrophone
from zerknij.platform.linux.session_lock import LinuxSessionLock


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
    capabilities: dict[str, Any] = {
        "session_lock": LinuxSessionLock(
            uid=uid,
            system_bus_address=system_bus_address,
            session_bus_address=session_bus_address,
        ),
        "media": LinuxMediaControl(bus_address=session_bus_address),
        "microphone": LinuxMicrophone(),
        "launcher": LinuxLauncher(),
    }
    return Platform(name="linux", **(capabilities | overrides))
