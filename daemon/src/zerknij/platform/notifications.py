"""Desktop notification monitor (Discord spec): overheard notifications and app badge counts.

Notification summaries and bodies are content (§6): implementations do not log them and do not
build error messages from them.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

# `NotificationMonitorError.kind` values.
NO_BUS = "no_bus"  # no connection to the notification bus
DISCONNECTED = "disconnected"  # the connection was lost
DENIED = "denied"  # the bus refused monitoring
BUS_ERROR = "bus_error"  # another failed bus call


@dataclass(frozen=True)
class NotifyCall:
    sender: str
    serial: int
    replaces_id: int
    summary: str
    body: str


@dataclass(frozen=True)
class NotifyReply:
    destination: str
    reply_serial: int
    notification_id: int


@dataclass(frozen=True)
class CloseCall:
    sender: str
    notification_id: int


@dataclass(frozen=True)
class LauncherUpdate:
    sender: str
    app_uri: str
    count: int


@dataclass(frozen=True)
class NameAppeared:
    name: str


@dataclass(frozen=True)
class NameVanished:
    name: str


NotificationInput = (
    NotifyCall | NotifyReply | CloseCall | LauncherUpdate | NameAppeared | NameVanished
)


class NotificationMonitorError(Exception):
    """A failed monitor; `kind` is one of the module constants (`NO_BUS`, `DISCONNECTED`,
    `DENIED`, `BUS_ERROR`).

    The message is built only from constants. `detail` is empty or a constant platform error name
    (e.g. a DBus error name, never its text).
    """

    def __init__(self, message: str, kind: str, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.detail = detail


class NotificationMonitor(Protocol):
    async def watch(
        self,
        sink: Callable[[NotificationInput], None],
        *,
        ready: Callable[[], None] | None = None,
    ) -> None:
        """Reports `NameAppeared` for every connection that exists at the start, then calls
        `ready` once, then reports live inputs; until cancelled.

        Nothing live reaches `sink` before `ready`, and nothing overheard while starting is lost.
        Raises NotificationMonitorError on failure.
        """
        ...

    async def process_name(self, sender: str) -> str | None:
        """Process name of connection `sender`; `None` when it cannot be read (also a vanished
        connection). Raises NotificationMonitorError (`DISCONNECTED`) when the connection is lost.
        """
        ...

    async def app_running(self, process_name: str) -> bool:
        """Whether a process named `process_name` has a connection now (a short-lived monitor, as
        `watch` would use); raises NotificationMonitorError.
        """
        ...
