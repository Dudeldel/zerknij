"""`discord` source on a private bus: monitor, fake Discord in a separate process (task D2).

Names and texts in the tests are fictitious.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import pytest
from dbus_fast import Message
from dbus_fast.aio import MessageBus
from pydantic import BaseModel
from structlog.testing import capture_logs

from tests.helpers.fake_dbus import (
    FakeDiscordApp,
    PrivateBus,
    export_notifications,
    start_private_bus,
)
from tests.helpers.wait import wait_until
from zerknij.core import supervisor as supervisor_module
from zerknij.core.clock import SystemClock
from zerknij.core.db import Database
from zerknij.core.errors import SourceFailure
from zerknij.core.events import Event, EventBus
from zerknij.core.store import StateStore
from zerknij.core.supervisor import SourceContext, Supervisor
from zerknij.core.topics import ErrorKind, TopicState, TopicStatus
from zerknij.modules.discord.logic import (
    DiscordState,
    NewItem,
    conversation_id,
)
from zerknij.modules.discord.source import DiscordSource
from zerknij.platform.linux.notifications import (
    DISCONNECTED_MESSAGE,
    NO_BUS_MESSAGE,
    LinuxNotificationMonitor,
)
from zerknij.platform.notifications import (
    DENIED,
    NameAppeared,
    NameVanished,
    NotificationInput,
    NotificationMonitorError,
    NotifyCall,
)
from zerknij.platform.notifications import DISCONNECTED as DISCONNECTED_KIND
from zerknij.platform.notifications import NO_BUS as NO_BUS_KIND

pytestmark = pytest.mark.linux_only

MAX_ITEMS = 20
NO_BUS = NO_BUS_MESSAGE
DISCONNECTED = DISCONNECTED_MESSAGE
DM = "Marta Wiśniewska"
DM_SUMMARY = f"⁨{DM}⁩"
DM_ID = conversation_id(DM)
NOT_RUNNING = {"running": False, "unread": 0, "conversations": []}
RUNNING_EMPTY = {"running": True, "unread": 0, "conversations": []}
SECRET_SENDER = "tajny-nadawca-xyz"
SECRET_CONVERSATION = "tajna-rozmowa-xyz"
SECRET_TEXT = "tajny-tekst-xyz"
SECRET_SUMMARY = f"⁨{SECRET_SENDER}⁩ (⁨{SECRET_CONVERSATION}⁩)"
SECRET_FRAGMENTS = ("tajny-", "tajna-")


@dataclass
class Rig:
    address: str
    store: StateStore
    monitor: LinuxNotificationMonitor
    source: DiscordSource
    events: list[Event] = field(default_factory=list)
    states: list[TopicState] = field(default_factory=list)

    def state(self) -> TopicState | None:
        return self.store.get("discord")

    def data(self) -> dict[str, Any] | None:
        state = self.state()
        return None if state is None or state.status != TopicStatus.OK else state.data

    def has(self, expected: dict[str, Any]) -> bool:
        return self.data() == expected

    def unread(self) -> int | None:
        data = self.data()
        return None if data is None else int(data["unread"])

    def rows(self) -> list[dict[str, Any]]:
        data = self.data()
        return [] if data is None else list(data["conversations"])

    def new_items(self) -> list[dict[str, Any]]:
        return [event.data for event in self.events if event.kind == "new_item"]


@contextlib.asynccontextmanager
async def running(address: str) -> AsyncIterator[Rig]:
    clock = SystemClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    monitor = LinuxNotificationMonitor(bus_address=address)
    source = DiscordSource(max_items=MAX_ITEMS, monitor=monitor)
    supervisor.add(source)
    rig = Rig(address, store, monitor, source)
    events = supervisor.events.subscribe()
    states = store.subscribe()

    async def collect_events() -> None:
        while True:
            rig.events.append(await events.next())

    async def collect_states() -> None:
        while True:
            batch = await states.next_batch()
            if "discord" in batch:
                rig.states.append(batch["discord"])

    collectors = [asyncio.create_task(collect_events()), asyncio.create_task(collect_states())]
    supervisor.start()
    try:
        yield rig
    finally:
        await supervisor.stop()
        for task in collectors:
            task.cancel()
        await asyncio.gather(*collectors, return_exceptions=True)


@pytest.fixture
async def bus() -> AsyncIterator[PrivateBus]:
    """A private bus with a fake notification server."""
    async with start_private_bus() as private:
        await export_notifications(private.address)
        yield private


class RecordingContext(SourceContext):
    """Source context that records every publication (without store coalescing)."""

    def __init__(self, supervisor: Supervisor) -> None:
        super().__init__(supervisor, "discord")
        self.published: list[dict[str, Any]] = []

    def publish(self, data: BaseModel) -> None:
        self.published.append(data.model_dump(mode="json"))
        super().publish(data)


def make_supervisor() -> Supervisor:
    clock = SystemClock()
    supervisor = Supervisor(StateStore(Database(None), clock), EventBus(clock), clock)
    supervisor.store.register("discord", volatile=True)
    return supervisor


def test_topic_and_volatile() -> None:
    source = DiscordSource(max_items=MAX_ITEMS, monitor=LinuxNotificationMonitor())
    assert source.topic == "discord"
    assert source.volatile is True


# --- monitor on a private bus ------


async def test_discord_started_before_monitor(bus: PrivateBus) -> None:
    async with FakeDiscordApp() as app:
        await app.start(bus.address)
        async with running(bus.address) as rig:
            await wait_until(lambda: rig.has(RUNNING_EMPTY), 2.0)


async def test_messages_and_reading(bus: PrivateBus) -> None:
    async with FakeDiscordApp() as app, running(bus.address) as rig:
        await app.start(bus.address)
        await wait_until(lambda: rig.has(RUNNING_EMPTY), 2.0)
        monitor = rig.monitor._monitor
        assert monitor is not None

        first = await app.notify(DM_SUMMARY, "Wrzucisz zrzut ekranu z błędem?")
        await wait_until(lambda: [row["unread"] for row in rig.rows()] == [1], 2.0)
        row = rig.rows()[0]
        assert {key: row[key] for key in ("id", "name", "kind")} == {
            "id": DM_ID,
            "name": DM,
            "kind": "dm",
        }
        assert row["last"]["sender"] == DM
        assert row["last"]["text"] == "Wrzucisz zrzut ekranu z błędem?"
        assert rig.unread() == 1
        assert rig.new_items() == [{"topic": "discord", "id": DM_ID, "title": DM}]

        second = await app.notify(DM_SUMMARY, "Jest już?", replaces_id=first)
        assert second == first
        await wait_until(lambda: [row["unread"] for row in rig.rows()] == [2], 2.0)
        assert rig.unread() == 2
        # Without `SeenStore`: every notification is a new event.
        assert rig.new_items() == [{"topic": "discord", "id": DM_ID, "title": DM}] * 2
        assert rig.rows()[0]["last"]["text"] == "Jest już?"

        await app.launcher(2)
        await wait_until(lambda: rig.unread() == 2, 2.0)

        await app.close(first)
        await wait_until(lambda: rig.rows() == [], 2.0)
        assert rig.unread() == 2  # the last `count` from LauncherEntry

        await app.launcher(0, visible=False)
        await wait_until(lambda: rig.has(RUNNING_EMPTY), 2.0)

        # The monitor sent nothing, so the bus did not disconnect it; the topic was never `stale`.
        assert rig.monitor._monitor is monitor and monitor.connected
        assert all(state.status == TopicStatus.OK for state in rig.states)
        assert len(rig.new_items()) == 2


async def test_copy_from_intermediary_is_ignored(bus: PrivateBus) -> None:
    async with FakeDiscordApp() as app, running(bus.address) as rig:
        await app.start(bus.address)
        await wait_until(lambda: rig.has(RUNNING_EMPTY), 2.0)
        await app.notify(DM_SUMMARY, "Cześć")
        await wait_until(lambda: len(rig.rows()) == 1, 2.0)
        before = rig.data()
        assert before is not None
        events = len(rig.events)

        intermediary = await MessageBus(bus_address=bus.address).connect()
        try:
            reply = await intermediary.call(
                Message(
                    destination="org.freedesktop.Notifications",
                    path="/org/freedesktop/Notifications",
                    interface="org.freedesktop.Notifications",
                    member="Notify",
                    signature="susssasa{sv}i",
                    body=["discord", 0, "", DM_SUMMARY, "Cześć", [], {}, -1],
                )
            )
            assert reply is not None and reply.body
        finally:
            intermediary.disconnect()
        # Barrier: monitor messages arrive in order, so after this change the copy has been handled.
        await app.launcher(7)
        await wait_until(lambda: rig.unread() == 7, 2.0)
        assert rig.rows() == before["conversations"]
        assert len(rig.events) == events


async def test_discord_started_after_monitor_keeps_first_message(bus: PrivateBus) -> None:
    async with running(bus.address) as rig, FakeDiscordApp() as app:
        await wait_until(lambda: rig.has(NOT_RUNNING), 2.0)
        await app.start(bus.address)
        await app.notify(DM_SUMMARY, "Pierwsza")
        await wait_until(lambda: len(rig.rows()) == 1, 2.0)
        data = rig.data()
        assert data is not None and data["running"] is True
        assert rig.rows()[0]["last"]["text"] == "Pierwsza"
        assert rig.new_items() == [{"topic": "discord", "id": DM_ID, "title": DM}]


async def test_closing_discord_clears_the_topic(bus: PrivateBus) -> None:
    async with FakeDiscordApp() as app, running(bus.address) as rig:
        await app.start(bus.address)
        await app.notify(DM_SUMMARY, "Cześć")
        await wait_until(lambda: len(rig.rows()) == 1, 2.0)
        await app.stop()
        await wait_until(lambda: rig.has(NOT_RUNNING), 2.0)


async def test_monitor_denied_is_unavailable_error() -> None:
    async with start_private_bus(deny_monitor=True) as private, running(private.address) as rig:
        await wait_until(
            lambda: (
                (s := rig.state()) is not None
                and s.error is not None
                and s.error.message.startswith("DBus: odmowa")
            ),
            2.0,
        )
        state = rig.state()
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.ERROR
        assert state.error.kind == ErrorKind.UNAVAILABLE
        assert state.error.message == (
            "DBus: odmowa monitora szyny (org.freedesktop.DBus.Error.AccessDenied)"
        )


async def test_missing_bus_is_source_failure() -> None:
    source = DiscordSource(
        max_items=MAX_ITEMS,
        monitor=LinuxNotificationMonitor(bus_address="unix:path=/nonexistent/zerknij-discord-bus"),
    )
    with pytest.raises(SourceFailure) as info:
        await asyncio.wait_for(source.run(SourceContext(make_supervisor(), "discord")), 2.0)
    assert info.value.kind == ErrorKind.UNAVAILABLE
    assert info.value.message == NO_BUS == "DBus: brak szyny sesji"


async def test_killed_bus_makes_topic_stale(monkeypatch: pytest.MonkeyPatch) -> None:
    # No quick retry: the `stale` from the disconnect is not overwritten by a missing bus.
    monkeypatch.setattr(supervisor_module, "EVENT_RESTART_MIN_S", 30.0)
    async with start_private_bus() as private, running(private.address) as rig:
        await wait_until(lambda: rig.has(NOT_RUNNING), 2.0)
        private.kill()
        await wait_until(
            lambda: (s := rig.state()) is not None and s.status == TopicStatus.STALE, 2.0
        )
        state = rig.state()
        assert state is not None and state.error is not None
        assert state.error.kind == ErrorKind.UNAVAILABLE
        assert state.error.message == DISCONNECTED == "DBus: rozłączono szynę sesji"
        assert state.data == NOT_RUNNING


async def test_restart_starts_from_empty_state(bus: PrivateBus) -> None:
    supervisor = make_supervisor()
    source = DiscordSource(
        max_items=MAX_ITEMS, monitor=LinuxNotificationMonitor(bus_address=bus.address)
    )
    async with FakeDiscordApp() as app:
        await app.start(bus.address)
        first = RecordingContext(supervisor)
        task = asyncio.create_task(source.run(first))
        await wait_until(lambda: RUNNING_EMPTY in first.published, 2.0)
        await app.notify(DM_SUMMARY, "Cześć")
        await wait_until(lambda: any(data["conversations"] for data in first.published), 2.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        second = RecordingContext(supervisor)
        task = asyncio.create_task(source.run(second))
        try:
            await wait_until(lambda: bool(second.published), 2.0)
            assert second.published[0] == RUNNING_EMPTY
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def test_cancel_disconnects_both_connections(bus: PrivateBus) -> None:
    linux_monitor = LinuxNotificationMonitor(bus_address=bus.address)
    source = DiscordSource(max_items=MAX_ITEMS, monitor=linux_monitor)
    context = RecordingContext(make_supervisor())
    task = asyncio.create_task(source.run(context))
    await wait_until(lambda: bool(context.published), 2.0)
    monitor, queries = linux_monitor._monitor, linux_monitor._queries
    assert monitor is not None and queries is not None
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await wait_until(lambda: not monitor.connected and not queries.connected, 1.0)
    assert linux_monitor._monitor is None and linux_monitor._queries is None


async def test_private_content_never_reaches_logs(
    bus: PrivateBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = DiscordState.apply

    def broken(self: DiscordState, item: NotificationInput, at: datetime) -> NewItem | None:
        if isinstance(item, NotifyCall) and "awaria" in item.body:
            raise ValueError(f"{item.summary} {item.body}")
        return original(self, item, at)

    monkeypatch.setattr(DiscordState, "apply", broken)
    with capture_logs() as logs:
        async with FakeDiscordApp() as app:
            await app.start(bus.address)
            async with running(bus.address) as rig:
                await wait_until(lambda: rig.has(RUNNING_EMPTY), 2.0)
                await app.notify(SECRET_SUMMARY, SECRET_TEXT)
                await wait_until(lambda: len(rig.rows()) == 1, 2.0)
                assert rig.rows()[0]["name"] == SECRET_CONVERSATION
                await app.notify(SECRET_SUMMARY, f"{SECRET_TEXT} awaria")
                await app.launcher(5)  # barrier: the message with the exception has been handled
                await wait_until(lambda: rig.unread() == 5, 2.0)
                assert rig.rows()[0]["unread"] == 1  # the source keeps running, message skipped
                await app.stop()
                await wait_until(lambda: rig.has(NOT_RUNNING), 2.0)
                state = rig.state()
                assert state is not None
                assert state.error is None or not any(
                    fragment in state.error.message for fragment in SECRET_FRAGMENTS
                )
    failed = [entry for entry in logs if entry["event"] == "discord_message_failed"]
    assert failed and all(entry["error"] == "ValueError" for entry in failed)
    assert set(failed[0]) <= {"event", "error", "log_level"}
    started = [entry for entry in logs if entry["event"] == "discord_monitor_started"]
    assert started and started[0]["connections"] == 1
    assert [entry["running"] for entry in logs if entry["event"] == "discord_running"] == [
        True,
        False,
    ]
    text = repr(logs)
    assert not any(fragment in text for fragment in SECRET_FRAGMENTS)
    assert "Marta" not in text


async def test_publishing_failure_is_contained_and_never_logs_content(
    bus: PrivateBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = DiscordState.data
    failures: list[str] = []

    def broken(self: DiscordState) -> Any:
        result = original(self)
        if not failures and any("awaria" in row.last.text for row in result.conversations):
            failures.append("raised")
            raise ValueError(f"{SECRET_SENDER} {SECRET_TEXT}")
        return result

    monkeypatch.setattr(DiscordState, "data", broken)
    with capture_logs() as logs:
        async with FakeDiscordApp() as app:
            await app.start(bus.address)
            async with running(bus.address) as rig:
                await wait_until(lambda: rig.has(RUNNING_EMPTY), 2.0)
                await app.notify(SECRET_SUMMARY, f"{SECRET_TEXT} awaria")
                await app.launcher(5)
                await wait_until(lambda: rig.unread() == 5, 2.0)  # the source keeps running
                state = rig.state()
                assert state is not None and state.error is None
    assert failures == ["raised"]
    failed = [entry for entry in logs if entry["event"] == "discord_message_failed"]
    assert failed and all(entry["error"] == "ValueError" for entry in failed)
    assert not any(entry["event"] == "source_crashed" for entry in logs)
    text = repr(logs)
    assert not any(fragment in text for fragment in SECRET_FRAGMENTS)


# --- neutral: a fake notification monitor ---


class FakeMonitor:
    """`NotificationMonitor` without a bus: connections by name, inputs pushed by the test."""

    def __init__(
        self,
        *,
        startup: tuple[str, ...] = (),
        names: dict[str, str] | None = None,
        watch_error: NotificationMonitorError | None = None,
        name_error: NotificationMonitorError | None = None,
        returns: bool = False,
    ) -> None:
        self.startup = startup
        self.names = names or {}
        self.watch_error = watch_error
        self.name_error = name_error
        self.returns = returns
        self.sink: Callable[[NotificationInput], None] | None = None

    async def watch(
        self,
        sink: Callable[[NotificationInput], None],
        *,
        ready: Callable[[], None] | None = None,
    ) -> None:
        if self.watch_error is not None:
            raise self.watch_error
        for name in self.startup:
            sink(NameAppeared(name))
        assert ready is not None
        ready()
        if self.returns:
            return
        self.sink = sink
        await asyncio.Event().wait()

    async def process_name(self, sender: str) -> str | None:
        if self.name_error is not None:
            raise self.name_error
        return self.names.get(sender)

    async def app_running(self, process_name: str) -> bool:
        return process_name in self.names.values()


async def run_fake(monitor: FakeMonitor) -> tuple[RecordingContext, asyncio.Task[None]]:
    context = RecordingContext(make_supervisor())
    source = DiscordSource(max_items=MAX_ITEMS, monitor=monitor)
    return context, asyncio.create_task(source.run(context))


async def test_fake_monitor_first_publication_after_startup_connections() -> None:
    monitor = FakeMonitor(startup=(":1.7", ":1.8"), names={":1.7": "Discord", ":1.8": "firefox"})
    context, task = await run_fake(monitor)
    try:
        await wait_until(lambda: monitor.sink is not None and bool(context.published), 2.0)
        assert context.published == [RUNNING_EMPTY]
        assert monitor.sink is not None
        monitor.sink(NotifyCall(":1.8", 1, 0, "⁨Obcy⁩", "Nie z Discorda"))
        monitor.sink(NotifyCall(":1.7", 2, 0, DM_SUMMARY, "Cześć"))
        await wait_until(lambda: len(context.published) == 2, 2.0)
        rows = context.published[-1]["conversations"]
        assert [(row["id"], row["last"]["text"]) for row in rows] == [(DM_ID, "Cześć")]
        monitor.sink(NameVanished(":1.7"))
        await wait_until(lambda: context.published[-1] == NOT_RUNNING, 2.0)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def test_fake_monitor_new_discord_connection() -> None:
    monitor = FakeMonitor(names={":1.9": "Discord"})
    context, task = await run_fake(monitor)
    try:
        await wait_until(lambda: monitor.sink is not None and bool(context.published), 2.0)
        assert context.published == [NOT_RUNNING]
        assert monitor.sink is not None
        monitor.sink(NameAppeared(":1.9"))
        monitor.sink(NotifyCall(":1.9", 1, 0, DM_SUMMARY, "Pierwsza"))
        await wait_until(lambda: bool(context.published[-1]["conversations"]), 2.0)
        assert context.published[-1]["running"] is True
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@pytest.mark.parametrize(
    ("kind", "message", "detail"),
    [
        (NO_BUS_KIND, "DBus: brak szyny sesji", ""),
        (DENIED, "DBus: odmowa monitora szyny (org.example.Denied)", "org.example.Denied"),
    ],
)
async def test_fake_monitor_watch_error_is_unavailable(
    kind: str, message: str, detail: str
) -> None:
    monitor = FakeMonitor(watch_error=NotificationMonitorError(message, kind, detail))
    source = DiscordSource(max_items=MAX_ITEMS, monitor=monitor)
    with pytest.raises(SourceFailure) as info:
        await asyncio.wait_for(source.run(SourceContext(make_supervisor(), "discord")), 2.0)
    assert (info.value.kind, info.value.message) == (ErrorKind.UNAVAILABLE, message)


async def test_fake_monitor_lost_bus_while_naming_is_unavailable() -> None:
    error = NotificationMonitorError(DISCONNECTED, DISCONNECTED_KIND)
    monitor = FakeMonitor(startup=(":1.7",), name_error=error)
    source = DiscordSource(max_items=MAX_ITEMS, monitor=monitor)
    with pytest.raises(SourceFailure) as info:
        await asyncio.wait_for(source.run(SourceContext(make_supervisor(), "discord")), 2.0)
    assert (info.value.kind, info.value.message) == (ErrorKind.UNAVAILABLE, DISCONNECTED)


async def test_fake_monitor_ending_watch_is_internal_error() -> None:
    source = DiscordSource(max_items=MAX_ITEMS, monitor=FakeMonitor(returns=True))
    with pytest.raises(SourceFailure) as info:
        await asyncio.wait_for(source.run(SourceContext(make_supervisor(), "discord")), 2.0)
    assert (info.value.kind, info.value.message) == (
        ErrorKind.INTERNAL,
        "Monitor Discorda zakończył się",
    )
