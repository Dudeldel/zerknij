"""systemd-logind: finding the graphical session and reading LockedHint (spec §7.1)."""

from dbus_fast.aio import MessageBus

from zerknij.integrations.dbus_util import (
    CALL_TIMEOUT_S,
    PROPERTIES_IFACE,
    call,
    get_property,
)

LOGIND = "org.freedesktop.login1"
MANAGER_PATH = "/org/freedesktop/login1"
SESSION_PATH_PREFIX = "/org/freedesktop/login1/session"
MANAGER_IFACE = "org.freedesktop.login1.Manager"
USER_IFACE = "org.freedesktop.login1.User"
SESSION_IFACE = "org.freedesktop.login1.Session"
GRAPHICAL_TYPES = frozenset({"wayland", "x11"})
MANAGER_RULE = f"type='signal',sender='{LOGIND}',path='{MANAGER_PATH}',interface='{MANAGER_IFACE}'"
# One rule for all sessions (the receiver checks the path of ours), so looking the session up
# again does not add rules.
SESSION_PROPERTIES_RULE = (
    f"type='signal',sender='{LOGIND}',interface='{PROPERTIES_IFACE}',member='PropertiesChanged',"
    f"path_namespace='{SESSION_PATH_PREFIX}',arg0='{SESSION_IFACE}'"
)


async def resolve_graphical_session(
    bus: MessageBus, uid: int, *, timeout_s: float | None = CALL_TIMEOUT_S
) -> str | None:
    """Object path of the user's graphical session, or None.

    A process outside the session (a systemd --user service) cannot use `session/auto`, so we take
    `User.Display`, and when it is empty, the first active graphical session from `ListSessions`.
    """
    user_path = (
        await call(
            bus,
            destination=LOGIND,
            path=MANAGER_PATH,
            interface=MANAGER_IFACE,
            member="GetUser",
            signature="u",
            body=[uid],
            timeout_s=timeout_s,
        )
    )[0]
    display = await get_property(bus, LOGIND, user_path, USER_IFACE, "Display", timeout_s=timeout_s)
    if display and display[1] not in ("", "/"):
        return str(display[1])
    sessions = (
        await call(
            bus,
            destination=LOGIND,
            path=MANAGER_PATH,
            interface=MANAGER_IFACE,
            member="ListSessions",
            timeout_s=timeout_s,
        )
    )[0]
    for _sid, session_uid, _user, _seat, session_path in sessions:
        if session_uid != uid:
            continue
        kind = await get_property(
            bus, LOGIND, session_path, SESSION_IFACE, "Type", timeout_s=timeout_s
        )
        session_class = await get_property(
            bus, LOGIND, session_path, SESSION_IFACE, "Class", timeout_s=timeout_s
        )
        active = await get_property(
            bus, LOGIND, session_path, SESSION_IFACE, "Active", timeout_s=timeout_s
        )
        if kind in GRAPHICAL_TYPES and session_class == "user" and active:
            return str(session_path)
    return None


async def locked_hint(
    bus: MessageBus, session_path: str, *, timeout_s: float | None = CALL_TIMEOUT_S
) -> bool:
    return bool(
        await get_property(
            bus, LOGIND, session_path, SESSION_IFACE, "LockedHint", timeout_s=timeout_s
        )
    )


async def manager_flag(
    bus: MessageBus, name: str, *, timeout_s: float | None = CALL_TIMEOUT_S
) -> bool:
    """`PreparingForSleep` or `PreparingForShutdown`: counterparts of the `PrepareFor*` signals."""
    return bool(
        await get_property(bus, LOGIND, MANAGER_PATH, MANAGER_IFACE, name, timeout_s=timeout_s)
    )


async def lock_session(
    bus: MessageBus, session_path: str, *, timeout_s: float | None = CALL_TIMEOUT_S
) -> None:
    """`Session.Lock`: logind asks the desktop to lock this session's screen (own session, no
    polkit).
    """
    await call(
        bus,
        destination=LOGIND,
        path=session_path,
        interface=SESSION_IFACE,
        member="Lock",
        timeout_s=timeout_s,
    )
