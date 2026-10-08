"""Akcja `meet.join`: adres z authuser, hub przy połączeniu, fallback i kody błędów (§9)."""

from datetime import UTC, datetime
from typing import Any

import pytest

from deskstation.actions.meet import meet_join_url, register_meet_actions
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.core.db import Database
from deskstation.core.store import StateStore
from deskstation.core.topics import ErrorKind
from deskstation.hubs.base import ExtensionTimeout
from deskstation.integrations.launcher import LaunchError
from deskstation.sources.calendar import CalendarData, CalendarEvent
from tests.helpers.clock import FakeClock
from tests.helpers.opener import RecordingOpener

EMAIL = "a@example.com"
MEET_URL = "https://meet.google.com/abc-defg-hij"
TARGET = "https://meet.google.com/abc-defg-hij?authuser=a@example.com"


def event(meet_url: str = MEET_URL, *, id: str = "evt-1") -> CalendarEvent:
    start = datetime(2026, 10, 2, 9, 0, tzinfo=UTC)
    return CalendarEvent(
        id=id,
        title="Daily",
        start=start,
        end=start,
        meet_url=meet_url,
        organizer=None,
        my_response="accepted",
        ongoing=True,
    )


class FakeHub:
    def __init__(
        self, *, connected: bool = True, autojoin: bool = True, error: Exception | None = None
    ) -> None:
        self._connected = connected
        self.autojoin = autojoin
        self.error = error
        self.calls: list[tuple[str, str]] = []

    @property
    def connected(self) -> bool:
        return self._connected

    async def meet_join(self, url: str, *, event_id: str) -> bool:
        self.calls.append((url, event_id))
        if self.error is not None:
            raise self.error
        return self.autojoin


def store_with(*events: CalendarEvent, stale: bool = False, no_data: bool = False) -> StateStore:
    store = StateStore(Database(None), FakeClock())
    store.register("calendar")
    if not no_data:
        store.publish("calendar", CalendarData(events=list(events), next_id=None))
    if stale:
        store.fail("calendar", ErrorKind.NETWORK, "Kalendarz: brak połączenia")
    return store


def build(
    store: StateStore, hub: FakeHub, opener: RecordingOpener | None = None
) -> tuple[ActionRegistry, RecordingOpener]:
    opener = opener or RecordingOpener()
    registry = ActionRegistry()
    register_meet_actions(registry, store=store, hub=hub, opener=opener, email=EMAIL)  # type: ignore[arg-type]
    return registry, opener


async def invoke(registry: ActionRegistry, params: dict[str, Any], *, active: bool = True) -> Any:
    return await registry.invoke("meet.join", params, active=active)


async def error_of(
    registry: ActionRegistry, params: dict[str, Any], *, active: bool = True
) -> ActionError:
    with pytest.raises(ActionError) as excinfo:
        await invoke(registry, params, active=active)
    return excinfo.value


def test_meet_join_url_examples() -> None:
    assert meet_join_url(MEET_URL, "ktos@example.invalid") == (
        "https://meet.google.com/abc-defg-hij?authuser=ktos@example.invalid"
    )
    assert (
        meet_join_url(
            "https://meet.google.com/abc-defg-hij?pli=1&authuser=0#x", "ktos@example.invalid"
        )
        == "https://meet.google.com/abc-defg-hij?pli=1&authuser=ktos@example.invalid"
    )
    assert meet_join_url(MEET_URL, "ktos+dom@example.invalid") == (
        "https://meet.google.com/abc-defg-hij?authuser=ktos%2Bdom@example.invalid"
    )
    assert meet_join_url("https://MEET.google.com/abc-defg-hij", "a@example.invalid") == (
        "https://meet.google.com/abc-defg-hij?authuser=a@example.invalid"
    )


def test_meet_join_url_drops_all_authuser() -> None:
    assert (
        meet_join_url(
            "https://meet.google.com/abc-defg-hij?authuser=inny@example.invalid&authuser=1", EMAIL
        )
        == TARGET
    )


def test_meet_join_url_non_meet_is_none() -> None:
    assert meet_join_url("https://zoom.us/j/123", EMAIL) is None
    assert meet_join_url("http://meet.google.com/abc-defg-hij", EMAIL) is None
    assert meet_join_url("https://meet.google.com.evil.example/abc", EMAIL) is None


async def test_connected_hub_autojoins() -> None:
    hub = FakeHub(connected=True, autojoin=True)
    registry, opener = build(store_with(event()), hub)
    assert await invoke(registry, {"event_id": "evt-1"}) == {"autojoin": True}
    assert hub.calls == [(TARGET, "evt-1")]
    assert opener.urls == []


async def test_disconnected_hub_opens_target() -> None:
    hub = FakeHub(connected=False)
    registry, opener = build(store_with(event()), hub)
    assert await invoke(registry, {"event_id": "evt-1"}) == {"autojoin": False}
    assert opener.urls == [TARGET]
    assert hub.calls == []


async def test_stale_topic_still_works() -> None:
    hub = FakeHub(connected=True, autojoin=False)
    registry, _ = build(store_with(event(), stale=True), hub)
    assert await invoke(registry, {"event_id": "evt-1"}) == {"autojoin": False}


async def test_unknown_or_missing_is_not_found() -> None:
    hub = FakeHub()
    for store in (
        store_with(event()),
        store_with(no_data=True),
        StateStore(Database(None), FakeClock()),
    ):
        if store.get("calendar") is None:
            store.register("calendar")
            store.fail("calendar", ErrorKind.NETWORK, "x")
        registry, _ = build(store, hub)
        error = await error_of(registry, {"event_id": "nieznane"})
        assert (error.code, error.message) == (
            "not_found",
            "meet.join: brak spotkania o tym id w temacie calendar",
        )


async def test_non_meet_url_opens_raw_without_hub() -> None:
    hub = FakeHub(connected=True)
    registry, opener = build(store_with(event("https://zoom.us/j/123")), hub)
    assert await invoke(registry, {"event_id": "evt-1"}) == {"autojoin": False}
    assert opener.urls == ["https://zoom.us/j/123"]
    assert hub.calls == []


async def test_hub_timeout_maps_to_timeout() -> None:
    hub = FakeHub(connected=True, error=ExtensionTimeout("Chrome: brak odpowiedzi"))
    registry, _ = build(store_with(event()), hub)
    assert (await error_of(registry, {"event_id": "evt-1"})).code == "timeout"


async def test_launch_error_maps_to_failed() -> None:
    hub = FakeHub(connected=False)
    registry, _ = build(store_with(event()), hub, RecordingOpener(error=LaunchError("x")))
    error = await error_of(registry, {"event_id": "evt-1"})
    assert (error.code, error.message) == ("failed", "meet.join: x")


async def test_locked_and_invalid_params() -> None:
    registry, _ = build(store_with(event()), FakeHub())
    assert (await error_of(registry, {"event_id": "evt-1"}, active=False)).code == "locked"
    assert (await error_of(registry, {"event_id": "evt-1", "x": 1})).code == "invalid_params"
