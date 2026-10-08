"""`health.extensions`: dostawca stanu rozszerzeń w `build_health` i `HealthSource`."""

from collections.abc import AsyncIterator
from datetime import datetime

import pytest

from deskstation.core.db import Database
from deskstation.core.events import EventBus
from deskstation.core.store import StateStore
from deskstation.core.supervisor import Supervisor
from deskstation.sources.health import (
    DaemonHealth,
    DisplayUsbHealth,
    ExtensionHealth,
    HealthSource,
    build_health,
)
from tests.helpers.clock import FakeClock
from tests.helpers.wait import wait_until

DETECTION = {"logind": "ok", "gnome": "ok"}


@pytest.fixture
async def supervisor() -> AsyncIterator[Supervisor]:
    clock = FakeClock()
    supervisor = Supervisor(StateStore(Database(None), clock), EventBus(clock), clock)
    yield supervisor
    await supervisor.stop()


def test_build_health_takes_extensions_from_provider() -> None:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    daemon = DaemonHealth(version="0.1.0", started_at=clock.now())
    since: datetime = clock.now()
    health = build_health(
        store,
        lambda: DETECTION,
        daemon,
        lambda: {"test": ExtensionHealth(connected=True, version="1.0", since=since)},
    )
    assert health.extensions["test"].connected is True
    assert health.extensions["test"].version == "1.0"
    assert health.extensions["test"].since == since


async def test_health_source_publishes_when_extension_state_changes(
    supervisor: Supervisor,
) -> None:
    store = supervisor.store
    since = supervisor.clock.now()
    connected = False

    def extensions() -> dict[str, ExtensionHealth]:
        return {"test": ExtensionHealth(connected=connected, version="1.0", since=since)}

    daemon = DaemonHealth(version="0.1.0", started_at=since)
    supervisor.add(
        HealthSource(
            store,
            lambda: dict(DETECTION),
            daemon,
            extensions=extensions,
            debounce_s=0.01,
            period_s=3600,
        )
    )
    supervisor.start()

    def published() -> object:
        state = store.get("health")
        if state is None or state.data is None:
            return None
        return state.data["extensions"]["test"]["connected"]

    await wait_until(lambda: published() is False)
    connected = True  # żaden inny temat się nie zmienia
    await wait_until(lambda: published() is True)


def test_build_health_display_usb_defaults_to_disabled() -> None:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    daemon = DaemonHealth(version="0.1.0", started_at=clock.now())
    health = build_health(store, lambda: DETECTION, daemon)
    assert health.display_usb == DisplayUsbHealth(state="disabled")


async def test_health_source_publishes_when_display_usb_changes(supervisor: Supervisor) -> None:
    store = supervisor.store
    since = supervisor.clock.now()
    usb = DisplayUsbHealth(state="searching")
    daemon = DaemonHealth(version="0.1.0", started_at=since)
    supervisor.add(
        HealthSource(
            store,
            lambda: dict(DETECTION),
            daemon,
            display_usb=lambda: usb,
            debounce_s=0.01,
            period_s=3600,
        )
    )
    supervisor.start()

    def published() -> object:
        state = store.get("health")
        if state is None or state.data is None:
            return None
        return state.data["display_usb"]

    await wait_until(lambda: published() == {**usb.model_dump(mode="json")})
    usb = DisplayUsbHealth(state="connected", port="/dev/ttyACM0", firmware="0.1.0", since=since)
    await wait_until(lambda: published() == usb.model_dump(mode="json"))
