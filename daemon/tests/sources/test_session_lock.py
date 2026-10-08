"""Blokada ekranu przez logind: `SessionSource.lock` i akcja `session.lock`."""

import pytest

from deskstation.actions.session import register_session_actions
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.core.clock import SystemClock
from deskstation.sources.session import SessionLockError, SessionSource
from tests.helpers.fake_dbus import UID, export_desktop

NO_LOGIND = "Blokada ekranu: logind (org.freedesktop.DBus.Error.ServiceUnknown)"
NO_SESSION = "Blokada ekranu: brak sesji graficznej"


def make_source(address: str) -> SessionSource:
    return SessionSource(
        SystemClock(), uid=UID, system_bus_address=address, session_bus_address=address
    )


def make_registry(address: str) -> ActionRegistry:
    registry = ActionRegistry()
    register_session_actions(registry, make_source(address))
    return registry


async def test_lock_calls_logind_on_the_graphical_session(private_bus: str) -> None:
    desktop = await export_desktop(private_bus)
    await make_source(private_bus).lock()
    assert desktop.session is not None
    assert desktop.session.lock_calls == 1


async def test_lock_without_logind_names_only_the_bus_error(private_bus: str) -> None:
    await export_desktop(private_bus, with_logind=False)
    with pytest.raises(SessionLockError) as excinfo:
        await make_source(private_bus).lock()
    assert excinfo.value.message == NO_LOGIND


async def test_lock_without_graphical_session(private_bus: str) -> None:
    desktop = await export_desktop(private_bus, display=("", "/"))
    with pytest.raises(SessionLockError) as excinfo:
        await make_source(private_bus).lock()
    assert excinfo.value.message == NO_SESSION
    assert desktop.session is not None
    assert desktop.session.lock_calls == 0


def test_action_is_registered(private_bus: str) -> None:
    assert make_registry(private_bus).names() == ["session.lock"]


async def test_action_locks(private_bus: str) -> None:
    desktop = await export_desktop(private_bus)
    assert await make_registry(private_bus).invoke("session.lock", {}, active=True) == {}
    assert desktop.session is not None
    assert desktop.session.lock_calls == 1


async def test_action_error_is_unavailable(private_bus: str) -> None:
    await export_desktop(private_bus, with_logind=False)
    with pytest.raises(ActionError) as excinfo:
        await make_registry(private_bus).invoke("session.lock", {}, active=True)
    assert (excinfo.value.code, excinfo.value.message) == ("unavailable", NO_LOGIND)
