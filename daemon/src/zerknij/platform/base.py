"""Platform capabilities: what the daemon may use on the operating system it runs on."""

from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar

from zerknij.platform.launcher import AppLauncher
from zerknij.platform.media import MediaControl
from zerknij.platform.microphone import Microphone
from zerknij.platform.notifications import NotificationMonitor
from zerknij.platform.serial import SerialPorts
from zerknij.platform.service import ServiceInstaller
from zerknij.platform.session_lock import SessionLock
from zerknij.platform.stats import SystemStats
from zerknij.platform.terminal import Terminal
from zerknij.platform.tray import TrayIcon


class Capability(StrEnum):
    """A platform capability; the value is the name used in messages."""

    SessionLock = "SessionLock"
    MediaControl = "MediaControl"
    Microphone = "Microphone"
    AppLauncher = "AppLauncher"
    Terminal = "Terminal"
    ServiceInstaller = "ServiceInstaller"
    SystemStats = "SystemStats"
    SerialPorts = "SerialPorts"
    NotificationMonitor = "NotificationMonitor"
    TrayIcon = "TrayIcon"


@dataclass(frozen=True)
class Platform:
    """The capabilities of one operating system; `None` means the capability is missing."""

    CAPABILITY_FIELDS: ClassVar[dict[str, Capability]] = {
        "session_lock": Capability.SessionLock,
        "media": Capability.MediaControl,
        "microphone": Capability.Microphone,
        "launcher": Capability.AppLauncher,
        "terminal": Capability.Terminal,
        "service": Capability.ServiceInstaller,
        "stats": Capability.SystemStats,
        "serial": Capability.SerialPorts,
        "notifications": Capability.NotificationMonitor,
        "tray": Capability.TrayIcon,
    }

    name: str
    session_lock: SessionLock | None = None
    media: MediaControl | None = None
    microphone: Microphone | None = None
    launcher: AppLauncher | None = None
    terminal: Terminal | None = None
    service: ServiceInstaller | None = None
    stats: SystemStats | None = None
    serial: SerialPorts | None = None
    notifications: NotificationMonitor | None = None
    tray: TrayIcon | None = None

    def available(self) -> frozenset[Capability]:
        return frozenset(
            capability
            for field, capability in self.CAPABILITY_FIELDS.items()
            if getattr(self, field) is not None
        )
