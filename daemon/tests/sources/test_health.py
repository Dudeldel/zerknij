import asyncio
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

import pytest

from deskstation.core.db import Database
from deskstation.core.events import EventBus
from deskstation.core.store import StateStore
from deskstation.core.supervisor import Supervisor
from deskstation.core.topics import ErrorKind, TopicStatus
from deskstation.sources import health as health_module
from deskstation.sources.health import DaemonHealth, HealthData, HealthSource, build_health
from tests.helpers.clock import FakeClock
from tests.helpers.sources import Value
from tests.helpers.wait import wait_until

DETECTION = {"logind": "ok", "gnome": "unavailable"}


def test_build_health_lists_other_sources() -> None:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    store.register("health")
    store.register("weather")
    store.register("clock", disabled_reason="wyłączone")
    store.publish("weather", Value(n=1))
    store.fail("weather", ErrorKind.NETWORK, "Open-Meteo: HTTP 503")
    daemon = DaemonHealth(version="0.1.0", started_at=clock.now())
    health = build_health(store, lambda: DETECTION, daemon)
    assert set(health.sources) == {"weather", "clock"}
    weather = health.sources["weather"]
    assert weather.status == TopicStatus.STALE
    assert weather.last_ok_at == clock.now()
    assert weather.error is not None and weather.error.kind == ErrorKind.NETWORK
    assert health.sources["clock"].status == TopicStatus.DISABLED
    assert health.sources["clock"].last_ok_at is None
    assert health.session_detection == DETECTION
    assert health.extensions == {}


@pytest.fixture
async def supervisor() -> AsyncIterator[Supervisor]:
    clock = FakeClock()
    supervisor = Supervisor(StateStore(Database(None), clock), EventBus(clock), clock)
    yield supervisor
    await supervisor.stop()


async def test_health_republishes_after_other_topic_changes(supervisor: Supervisor) -> None:
    store = supervisor.store
    store.register("weather")
    daemon = DaemonHealth(version="0.1.0", started_at=supervisor.clock.now())
    supervisor.add(HealthSource(store, lambda: DETECTION, daemon, debounce_s=0.01, period_s=3600))
    supervisor.start()

    def weather_status() -> object:
        health = store.get("health")
        if health is None or health.data is None:
            return None
        return health.data["sources"]["weather"]["status"]

    await wait_until(lambda: weather_status() == "error")
    store.publish("weather", Value(n=1))
    await wait_until(lambda: weather_status() == "ok")


def test_build_health_last_ok_at_is_last_success() -> None:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    store.register("weather")
    store.register("jira")
    store.publish("weather", Value(n=1))
    published_at = clock.now()
    clock.advance(60)
    store.fail("weather", ErrorKind.NETWORK, "Open-Meteo: HTTP 503")
    health = build_health(
        store, lambda: DETECTION, DaemonHealth(version="0.1.0", started_at=published_at)
    )
    weather = health.sources["weather"]
    assert weather.last_ok_at == published_at
    assert weather.error is not None and weather.error.since == clock.now()
    assert health.sources["jira"].status == TopicStatus.ERROR
    assert health.sources["jira"].last_ok_at is None


def health_data(store: StateStore) -> dict[str, Any] | None:
    state = store.get("health")
    return None if state is None else state.data


async def test_health_republishes_every_period(supervisor: Supervisor) -> None:
    store = supervisor.store
    clock = supervisor.clock
    assert isinstance(clock, FakeClock)
    store.register("weather")
    store.publish("weather", Value(n=1))
    daemon = DaemonHealth(version="0.1.0", started_at=clock.now())
    supervisor.add(HealthSource(store, lambda: DETECTION, daemon, debounce_s=3600, period_s=0.05))
    supervisor.start()

    def weather_last_ok() -> datetime | None:
        data = health_data(store)
        if data is None:
            return None
        return datetime.fromisoformat(data["sources"]["weather"]["last_ok_at"])

    await wait_until(lambda: weather_last_ok() == clock.now())
    clock.advance(60)
    store.publish("weather", Value(n=1))  # te same dane: subskrybenci nie dostają powiadomienia
    await wait_until(lambda: weather_last_ok() == clock.now())


async def test_health_rebuilds_once_per_debounce_window(
    supervisor: Supervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    builds = 0
    real_build = health_module.build_health

    def counting_build(*args: Any) -> HealthData:
        nonlocal builds
        builds += 1
        return real_build(*args)

    monkeypatch.setattr(health_module, "build_health", counting_build)
    store = supervisor.store
    store.register("weather")
    daemon = DaemonHealth(version="0.1.0", started_at=supervisor.clock.now())
    supervisor.add(HealthSource(store, lambda: DETECTION, daemon, debounce_s=0.2, period_s=3600))
    supervisor.start()
    await wait_until(lambda: builds == 1)
    await asyncio.sleep(0.3)
    assert builds == 1  # własna publikacja nie wywołuje przebudowy
    store.publish("weather", Value(n=1))
    await asyncio.sleep(0.01)
    store.publish("weather", Value(n=2))  # w trakcie zbierania zmian po pierwszej
    await wait_until(lambda: builds == 2)
    await asyncio.sleep(0.5)
    assert builds == 2


async def test_health_follows_detection_changes(supervisor: Supervisor) -> None:
    store = supervisor.store
    detection = dict(DETECTION)
    daemon = DaemonHealth(version="0.1.0", started_at=supervisor.clock.now())
    supervisor.add(
        HealthSource(store, lambda: dict(detection), daemon, debounce_s=0.01, period_s=3600)
    )
    supervisor.start()

    def gnome() -> object:
        data = health_data(store)
        return None if data is None else data["session_detection"]["gnome"]

    await wait_until(lambda: gnome() == "unavailable")
    detection["gnome"] = "ok"  # bez zmiany tematu `session`
    await wait_until(lambda: gnome() == "ok")


def count_builds(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Licznik przebudów `health` (lista z jednym elementem, żeby test widział zmiany)."""
    builds = [0]
    real_build = health_module.build_health

    def counting_build(*args: Any) -> HealthData:
        builds[0] += 1
        return real_build(*args)

    monkeypatch.setattr(health_module, "build_health", counting_build)
    return builds


def source_health(store: StateStore, name: str) -> dict[str, Any] | None:
    data = health_data(store)
    return None if data is None else data["sources"].get(name)


async def test_volatile_topic_data_change_does_not_rebuild_health(
    supervisor: Supervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    builds = count_builds(monkeypatch)
    store = supervisor.store
    store.register("system", volatile=True)
    daemon = DaemonHealth(version="0.1.0", started_at=supervisor.clock.now())
    supervisor.add(HealthSource(store, lambda: DETECTION, daemon, debounce_s=0.01, period_s=3600))
    supervisor.start()
    await wait_until(lambda: builds[0] == 1)
    store.publish("system", Value(n=1))  # error → ok: inna para (status, error)
    await wait_until(lambda: (source_health(store, "system") or {}).get("status") == "ok")
    assert builds[0] == 2
    store.publish("system", Value(n=2))
    await asyncio.sleep(0.05)
    store.publish("system", Value(n=3))
    await asyncio.sleep(0.2)
    assert builds[0] == 2


async def test_volatile_topic_status_change_rebuilds_health(supervisor: Supervisor) -> None:
    store = supervisor.store
    store.register("system", volatile=True)
    daemon = DaemonHealth(version="0.1.0", started_at=supervisor.clock.now())
    supervisor.add(HealthSource(store, lambda: DETECTION, daemon, debounce_s=0.01, period_s=3600))
    supervisor.start()

    def system_status() -> object:
        return (source_health(store, "system") or {}).get("status")

    await wait_until(lambda: system_status() == "error")
    store.publish("system", Value(n=1))
    await wait_until(lambda: system_status() == "ok")
    store.fail("system", ErrorKind.UNAVAILABLE, "Brak odczytu /proc/stat")
    await wait_until(lambda: system_status() == "stale")
    health = source_health(store, "system")
    assert health is not None and health["error"]["message"] == "Brak odczytu /proc/stat"
    store.publish("system", Value(n=2))
    await wait_until(lambda: system_status() == "ok")


async def test_regular_topic_change_rebuilds_with_current_volatile_last_ok_at(
    supervisor: Supervisor,
) -> None:
    store = supervisor.store
    clock = supervisor.clock
    assert isinstance(clock, FakeClock)
    store.register("system", volatile=True)
    store.register("weather")
    store.publish("system", Value(n=1))
    daemon = DaemonHealth(version="0.1.0", started_at=clock.now())
    supervisor.add(HealthSource(store, lambda: DETECTION, daemon, debounce_s=0.01, period_s=3600))
    supervisor.start()

    def system_last_ok() -> datetime | None:
        health = source_health(store, "system")
        if health is None or health["last_ok_at"] is None:
            return None
        return datetime.fromisoformat(health["last_ok_at"])

    first = clock.now()
    await wait_until(lambda: system_last_ok() == first)
    clock.advance(60)
    store.publish("system", Value(n=2))
    await asyncio.sleep(0.1)
    assert system_last_ok() == first  # sama zmiana danych tematu ulotnego: bez przebudowy
    store.publish("weather", Value(n=1))
    await wait_until(lambda: system_last_ok() == clock.now())
