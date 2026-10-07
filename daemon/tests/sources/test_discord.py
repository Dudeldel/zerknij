"""Źródło `discord` na prywatnej szynie: monitor, atrapa Discorda w osobnym procesie (zadanie D2).

Nazwy i teksty w testach są fikcyjne.
"""

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from dbus_fast import Message
from dbus_fast.aio import MessageBus
from pydantic import BaseModel
from structlog.testing import capture_logs

from deskstation.core import supervisor as supervisor_module
from deskstation.core.clock import SystemClock
from deskstation.core.db import Database
from deskstation.core.errors import SourceFailure
from deskstation.core.events import Event, EventBus
from deskstation.core.store import StateStore
from deskstation.core.supervisor import SourceContext, Supervisor
from deskstation.core.topics import ErrorKind, TopicState, TopicStatus
from deskstation.sources.discord import (
    DISCONNECTED,
    NO_BUS,
    DiscordSource,
    is_discord_pid,
    read_comm,
)
from deskstation.sources.discord_logic import (
    BusInput,
    DiscordState,
    NewItem,
    NotifyCall,
    conversation_id,
)
from tests.helpers.fake_dbus import (
    FakeDiscordApp,
    PrivateBus,
    export_notifications,
    start_private_bus,
)
from tests.helpers.wait import wait_until

MAX_ITEMS = 20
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
    source = DiscordSource(max_items=MAX_ITEMS, bus_address=address)
    supervisor.add(source)
    rig = Rig(address, store, source)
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
    """Prywatna szyna z atrapą serwera powiadomień."""
    async with start_private_bus() as private:
        await export_notifications(private.address)
        yield private


class RecordingContext(SourceContext):
    """Kontekst źródła, który zapisuje każdą publikację (bez koalescencji magazynu)."""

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


# --- read_comm i is_discord_pid ---


def test_read_comm(tmp_path: Path) -> None:
    (tmp_path / "10").mkdir()
    (tmp_path / "10" / "comm").write_bytes(b"Discord\n")
    (tmp_path / "11").mkdir()
    (tmp_path / "11" / "comm").write_bytes(b"\xff\xfeDiscord\n")
    assert read_comm(10, proc=tmp_path) == "Discord"
    assert read_comm(12, proc=tmp_path) is None
    assert read_comm(11, proc=tmp_path) is None


def test_is_discord_pid() -> None:
    assert is_discord_pid(None) is False
    assert is_discord_pid(os.getpid()) is False


async def test_fake_app_process_is_discord(bus: PrivateBus) -> None:
    async with FakeDiscordApp() as app:
        await app.start(bus.address)
        assert read_comm(app.pid) == "Discord"
        assert is_discord_pid(app.pid)


def test_topic_and_volatile() -> None:
    source = DiscordSource(max_items=MAX_ITEMS)
    assert source.topic == "discord"
    assert source.volatile is True


# --- monitor na prywatnej szynie ---


async def test_discord_started_before_monitor(bus: PrivateBus) -> None:
    async with FakeDiscordApp() as app:
        await app.start(bus.address)
        async with running(bus.address) as rig:
            await wait_until(lambda: rig.has(RUNNING_EMPTY), 2.0)


async def test_messages_and_reading(bus: PrivateBus) -> None:
    async with FakeDiscordApp() as app, running(bus.address) as rig:
        await app.start(bus.address)
        await wait_until(lambda: rig.has(RUNNING_EMPTY), 2.0)
        monitor = rig.source._monitor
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
        # Bez `SeenStore`: każde powiadomienie to nowe zdarzenie.
        assert rig.new_items() == [{"topic": "discord", "id": DM_ID, "title": DM}] * 2
        assert rig.rows()[0]["last"]["text"] == "Jest już?"

        await app.launcher(2)
        await wait_until(lambda: rig.unread() == 2, 2.0)

        await app.close(first)
        await wait_until(lambda: rig.rows() == [], 2.0)
        assert rig.unread() == 2  # ostatni `count` z LauncherEntry

        await app.launcher(0, visible=False)
        await wait_until(lambda: rig.has(RUNNING_EMPTY), 2.0)

        # Monitor nic nie wysłał, więc szyna go nie rozłączyła, a temat ani razu nie był `stale`.
        assert rig.source._monitor is monitor and monitor.connected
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
        # Bariera: wiadomości monitora idą po kolei, więc po tej zmianie kopia jest już obsłużona.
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
        max_items=MAX_ITEMS, bus_address="unix:path=/nonexistent/deskstation-discord-bus"
    )
    with pytest.raises(SourceFailure) as info:
        await asyncio.wait_for(source.run(SourceContext(make_supervisor(), "discord")), 2.0)
    assert info.value.kind == ErrorKind.UNAVAILABLE
    assert info.value.message == NO_BUS == "DBus: brak szyny sesji"


async def test_killed_bus_makes_topic_stale(monkeypatch: pytest.MonkeyPatch) -> None:
    # Bez szybkiego ponowienia: `stale` z rozłączenia nie zostaje nadpisane brakiem szyny.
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
    source = DiscordSource(max_items=MAX_ITEMS, bus_address=bus.address)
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
    source = DiscordSource(max_items=MAX_ITEMS, bus_address=bus.address)
    context = RecordingContext(make_supervisor())
    task = asyncio.create_task(source.run(context))
    await wait_until(lambda: bool(context.published), 2.0)
    monitor, queries = source._monitor, source._queries
    assert monitor is not None and queries is not None
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await wait_until(lambda: not monitor.connected and not queries.connected, 1.0)
    assert source._monitor is None and source._queries is None


async def test_private_content_never_reaches_logs(
    bus: PrivateBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = DiscordState.apply

    def broken(self: DiscordState, item: BusInput, at: datetime) -> NewItem | None:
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
                await app.launcher(5)  # bariera: wiadomość z wyjątkiem jest już obsłużona
                await wait_until(lambda: rig.unread() == 5, 2.0)
                assert rig.rows()[0]["unread"] == 1  # źródło działa dalej, wiadomość pominięta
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
                await wait_until(lambda: rig.unread() == 5, 2.0)  # źródło działa dalej
                state = rig.state()
                assert state is not None and state.error is None
    assert failures == ["raised"]
    failed = [entry for entry in logs if entry["event"] == "discord_message_failed"]
    assert failed and all(entry["error"] == "ValueError" for entry in failed)
    assert not any(entry["event"] == "source_crashed" for entry in logs)
    text = repr(logs)
    assert not any(fragment in text for fragment in SECRET_FRAGMENTS)
