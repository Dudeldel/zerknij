"""Niskopoziomowe wywołania DBus bez introspekcji (dbus-fast)."""

import asyncio
import contextlib
from typing import Any

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus

DBUS_NAME = "org.freedesktop.DBus"
DBUS_PATH = "/org/freedesktop/DBus"
PROPERTIES_IFACE = "org.freedesktop.DBus.Properties"
NAME_HAS_NO_OWNER = "org.freedesktop.DBus.Error.NameHasNoOwner"
CALL_TIMEOUT_S = 2.0


class DBusCallError(Exception):
    def __init__(self, name: str, text: str) -> None:
        super().__init__(f"{name}: {text}")
        self.name = name


async def connect(address: str | None, bus_type: BusType) -> MessageBus:
    """Łączy z szyną o podanym adresie albo z domyślną szyną `bus_type`."""
    if address is not None:
        return await MessageBus(bus_address=address).connect()
    return await MessageBus(bus_type=bus_type).connect()


async def wait_disconnected(bus: MessageBus) -> None:
    """Czeka na rozłączenie szyny, także zerwanie (wtedy dbus-fast rzuca np. EOFError)."""
    with contextlib.suppress(Exception):
        await bus.wait_for_disconnect()  # type: ignore[no-untyped-call]


async def call(
    bus: MessageBus,
    *,
    destination: str,
    path: str,
    interface: str,
    member: str,
    signature: str = "",
    body: list[Any] | None = None,
    timeout_s: float | None = CALL_TIMEOUT_S,
) -> list[Any]:
    """Wywołanie metody; każdy błąd, brak odpowiedzi w `timeout_s` i zerwana szyna to DBusCallError.

    `timeout_s=None` wyłącza limit (wołający pilnuje czasu sam).
    """
    target = f"{destination} {interface}.{member}"
    if not bus.connected:
        # Wysłanie przez zamknięte gniazdo zostawia w dbus-fast niepobrany wyjątek.
        raise DBusCallError("Disconnected", target)
    message = Message(
        destination=destination,
        path=path,
        interface=interface,
        member=member,
        signature=signature,
        body=body or [],
    )
    try:
        reply = await asyncio.wait_for(bus.call(message), timeout_s)
    except TimeoutError:
        raise DBusCallError("Timeout", f"{target}: brak odpowiedzi w {timeout_s} s") from None
    except (EOFError, OSError) as exc:
        raise DBusCallError("Disconnected", f"{target}: {type(exc).__name__}") from exc
    if reply is None:
        raise DBusCallError("NoReply", target)
    if reply.message_type == MessageType.ERROR:
        text = str(reply.body[0]) if reply.body else ""
        raise DBusCallError(reply.error_name or "Error", text)
    return list(reply.body)


async def get_property(
    bus: MessageBus,
    destination: str,
    path: str,
    interface: str,
    name: str,
    *,
    timeout_s: float | None = CALL_TIMEOUT_S,
) -> Any:
    body = await call(
        bus,
        destination=destination,
        path=path,
        interface=PROPERTIES_IFACE,
        member="Get",
        signature="ss",
        body=[interface, name],
        timeout_s=timeout_s,
    )
    if not body:
        raise DBusCallError("InvalidReply", f"{destination} {interface}.{name}: pusta odpowiedź")
    value = body[0]
    return value.value if isinstance(value, Variant) else value


async def add_match(
    bus: MessageBus, rule: str, *, timeout_s: float | None = CALL_TIMEOUT_S
) -> None:
    await call(
        bus,
        destination=DBUS_NAME,
        path=DBUS_PATH,
        interface=DBUS_NAME,
        member="AddMatch",
        signature="s",
        body=[rule],
        timeout_s=timeout_s,
    )


async def name_owner(
    bus: MessageBus, name: str, *, timeout_s: float | None = CALL_TIMEOUT_S
) -> str | None:
    """Unikalna nazwa połączenia, które ma teraz `name`, albo None, gdy nikt jej nie ma."""
    try:
        body = await call(
            bus,
            destination=DBUS_NAME,
            path=DBUS_PATH,
            interface=DBUS_NAME,
            member="GetNameOwner",
            signature="s",
            body=[name],
            timeout_s=timeout_s,
        )
    except DBusCallError as exc:
        if exc.name == NAME_HAS_NO_OWNER:
            return None
        raise
    return str(body[0])


def name_owner_rule(name: str) -> str:
    """Reguła dla `NameOwnerChanged` jednej nazwy; nadawcą jest zawsze sama szyna."""
    return (
        f"type='signal',sender='{DBUS_NAME}',path='{DBUS_PATH}',interface='{DBUS_NAME}',"
        f"member='NameOwnerChanged',arg0='{name}'"
    )


def owner_change(msg: Message, name: str) -> tuple[bool, str | None]:
    """(czy to zmiana właściciela `name`, nowy właściciel albo None).

    Pole `sender` ustawia szyna, więc `NameOwnerChanged` od kogokolwiek poza nią jest
    podróbką i zostaje pominięty.
    """
    if (
        msg.message_type != MessageType.SIGNAL
        or msg.sender != DBUS_NAME
        or msg.path != DBUS_PATH
        or msg.interface != DBUS_NAME
        or msg.member != "NameOwnerChanged"
        or msg.signature != "sss"
        or msg.body[0] != name
    ):
        return False, None
    return True, str(msg.body[2]) or None
