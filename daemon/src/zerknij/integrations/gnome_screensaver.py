"""GNOME ScreenSaver on the session bus (spec §7.1, fallback source)."""

from dbus_fast.aio import MessageBus

from zerknij.integrations.dbus_util import CALL_TIMEOUT_S, call

NAME = "org.gnome.ScreenSaver"
PATH = "/org/gnome/ScreenSaver"
IFACE = "org.gnome.ScreenSaver"
ACTIVE_CHANGED_RULE = (
    f"type='signal',sender='{NAME}',path='{PATH}',interface='{IFACE}',member='ActiveChanged'"
)


async def get_active(bus: MessageBus, *, timeout_s: float | None = CALL_TIMEOUT_S) -> bool:
    body = await call(
        bus, destination=NAME, path=PATH, interface=IFACE, member="GetActive", timeout_s=timeout_s
    )
    return bool(body[0])
