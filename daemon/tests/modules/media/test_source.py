"""`media` source on a private bus with a fake MPRIS player (M7, task 2)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from structlog.testing import capture_logs

from tests.helpers.fake_dbus import start_private_bus
from tests.helpers.fake_mpris import ExportPlayer, export_player, track_metadata
from tests.helpers.wait import wait_until
from zerknij.core.actions import ActionError
from zerknij.core.clock import SystemClock
from zerknij.core.db import Database
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus
from zerknij.core.store import StateStore
from zerknij.core.supervisor import SourceContext, Supervisor
from zerknij.core.topics import ErrorKind, TopicState, TopicStatus
from zerknij.modules.media import source as media_module
from zerknij.modules.media.config import MediaConfig
from zerknij.modules.media.source import MediaSource, unavailable_data
from zerknij.platform.linux.dbus import DBUS_NAME, DBUS_PATH, call
from zerknij.platform.linux.media import MPRIS_PATH, LinuxMediaControl

pytestmark = pytest.mark.linux_only

CONFIG = MediaConfig(player="testplayer")
PLAYING = {
    "available": True,
    "player": "testplayer",
    "status": "playing",
    "title": "Tytuł",
    "artist": "A, B",
    "album": "Album",
    "art_url": "https://i.example.invalid/a.jpg",
}
UNAVAILABLE = {
    "available": False,
    "player": "testplayer",
    "status": "stopped",
    "title": None,
    "artist": None,
    "album": None,
    "art_url": None,
}


@dataclass
class Running:
    store: StateStore
    source: MediaSource
    supervisor: Supervisor
    control: LinuxMediaControl

    def state(self) -> TopicState | None:
        return self.store.get("media")

    def data(self) -> dict[str, Any] | None:
        state = self.state()
        return None if state is None else state.data

    def has(self, expected: dict[str, Any]) -> bool:
        state = self.state()
        return state is not None and state.status == TopicStatus.OK and state.data == expected


@pytest.fixture
async def running(private_bus: str) -> AsyncIterator[Running]:
    clock = SystemClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    control = LinuxMediaControl(bus_address=private_bus)
    source = MediaSource(CONFIG, control)
    supervisor.add(source)
    supervisor.start()
    yield Running(store, source, supervisor, control)
    await supervisor.stop()


def test_unavailable_data() -> None:
    assert unavailable_data("testplayer").model_dump() == UNAVAILABLE
    assert MediaSource(CONFIG, LinuxMediaControl()).player == "testplayer"


def watch_bus(control: LinuxMediaControl) -> MessageBus | None:
    """The connection of the running `watch` of the test player."""
    watch = control._watches.get("testplayer")
    return None if watch is None else watch.bus


async def name_has_owner(bus: MessageBus, name: str) -> bool:
    body = await call(
        bus,
        destination=DBUS_NAME,
        path=DBUS_PATH,
        interface=DBUS_NAME,
        member="NameHasOwner",
        signature="s",
        body=[name],
    )
    return bool(body[0])


async def test_without_player_topic_is_ok_and_unavailable(running: Running) -> None:
    await wait_until(lambda: running.has(UNAVAILABLE), timeout=1.0)


async def test_player_started_later_is_published(running: Running, players: ExportPlayer) -> None:
    await wait_until(lambda: running.has(UNAVAILABLE), timeout=1.0)
    await players(status="Playing", metadata=track_metadata())
    await wait_until(lambda: running.has(PLAYING), timeout=1.0)


async def test_player_change_is_published(running: Running, players: ExportPlayer) -> None:
    handle = await players(status="Playing", metadata=track_metadata())
    await wait_until(lambda: running.has(PLAYING), timeout=1.0)
    handle.player.set(status="Paused", metadata=track_metadata(title="Inny"))
    await wait_until(
        lambda: running.has({**PLAYING, "status": "paused", "title": "Inny"}), timeout=1.0
    )


async def test_quit_and_re_export_follow_the_name_owner(
    running: Running, players: ExportPlayer
) -> None:
    handle = await players(status="Playing", metadata=track_metadata())
    await wait_until(lambda: running.has(PLAYING), timeout=1.0)
    await handle.quit()
    await wait_until(lambda: running.has(UNAVAILABLE), timeout=1.0)
    await players(status="Playing", metadata=track_metadata())
    await wait_until(lambda: running.has(PLAYING), timeout=1.0)


async def test_signal_from_another_connection_is_ignored(
    running: Running, players: ExportPlayer, private_bus: str
) -> None:
    handle = await players(status="Playing", metadata=track_metadata())
    await wait_until(lambda: running.has(PLAYING), timeout=1.0)
    reads = handle.player.reads
    bus = watch_bus(running.control)
    assert bus is not None and bus.unique_name is not None
    spoof = await MessageBus(bus_address=private_bus).connect()
    try:
        # Sent directly to the source's connection: bypasses the AddMatch rule, so only the sender
        # check in `is_player_change` stops it.
        await spoof.send(
            Message(
                message_type=MessageType.SIGNAL,
                destination=bus.unique_name,
                path=MPRIS_PATH,
                interface="org.freedesktop.DBus.Properties",
                member="PropertiesChanged",
                signature="sa{sv}as",
                body=[
                    "org.mpris.MediaPlayer2.Player",
                    {"Metadata": Variant("a{sv}", track_metadata(title="Fałsz"))},
                    [],
                ],
            )
        )
        await asyncio.sleep(0.2)
    finally:
        spoof.disconnect()
    assert running.has(PLAYING)
    assert handle.player.reads == reads  # the forgery triggered no read
    handle.player.set(status="Paused")  # the owner's signal still works
    await wait_until(lambda: running.has({**PLAYING, "status": "paused"}), timeout=1.0)


async def test_signals_during_a_read_give_a_single_next_read(
    running: Running, players: ExportPlayer
) -> None:
    handle = await players(status="Playing", metadata=track_metadata())
    await wait_until(lambda: running.has(PLAYING), timeout=1.0)
    handle.player.read_delay = 0.15  # a read (two `Get`s) takes about 0.3 s
    reads = handle.player.reads
    handle.player.set(status="Paused")  # starts a read
    await wait_until(lambda: handle.player.reads > reads, timeout=1.0)
    for n in range(10):  # 10 signals during a single read
        handle.player.set(metadata=track_metadata(title=f"T{n}"))
    await wait_until(
        lambda: running.has({**PLAYING, "status": "paused", "title": "T9"}), timeout=3.0
    )
    await asyncio.sleep(0.5)
    assert handle.player.reads - reads == 4  # a read in progress and exactly one more


async def test_no_republish_when_data_is_unchanged(running: Running, players: ExportPlayer) -> None:
    handle = await players(status="Playing", metadata=track_metadata())
    await wait_until(lambda: running.has(PLAYING), timeout=1.0)
    first = running.state()
    assert first is not None
    handle.player.set(status="Playing")  # the same state
    await asyncio.sleep(0.2)
    assert running.state() == first


async def test_track_title_never_reaches_logs(running: Running, players: ExportPlayer) -> None:
    with capture_logs() as logs:
        handle = await players(status="Playing", metadata=track_metadata(title="SEKRET-TYTUŁ"))
        await wait_until(lambda: (running.data() or {}).get("title") == "SEKRET-TYTUŁ", 1.0)
        handle.player.set(metadata=track_metadata(title="SEKRET-TYTUŁ-2", artist=["SEKRET-A"]))
        await wait_until(lambda: (running.data() or {}).get("title") == "SEKRET-TYTUŁ-2", 1.0)
        await handle.quit()
        await wait_until(lambda: running.has(UNAVAILABLE), timeout=1.0)
    assert any(entry["event"] == "media_player_changed" for entry in logs)
    assert "SEKRET" not in repr(logs)


async def test_unexpected_read_error_is_reported_with_constant_message(
    running: Running, players: ExportPlayer
) -> None:
    handle = await players(status="Playing", metadata=track_metadata())
    await wait_until(lambda: running.has(PLAYING), timeout=1.0)
    handle.player.fail_reads_with = "org.example.Error.Broken"
    handle.player.set(status="Paused")
    await wait_until(
        lambda: (s := running.state()) is not None and s.status == TopicStatus.STALE, 2.0
    )
    state = running.state()
    assert state is not None and state.error is not None
    assert state.error.kind == ErrorKind.UNAVAILABLE
    assert state.error.message == "MPRIS: org.example.Error.Broken"
    assert "SEKRET" not in state.error.message
    handle.player.fail_reads_with = None
    handle.player.set(status="Playing")
    await wait_until(lambda: running.has(PLAYING), timeout=2.0)


async def test_killed_bus_ends_run_with_source_failure() -> None:
    async with start_private_bus() as bus:
        clock = SystemClock()
        store = StateStore(Database(None), clock)
        supervisor = Supervisor(store, EventBus(clock), clock)
        source = MediaSource(CONFIG, LinuxMediaControl(bus_address=bus.address))
        supervisor.add(source)
        task = asyncio.create_task(source.run(SourceContext(supervisor, "media")))
        handle = await export_player(bus.address, status="Playing", metadata=track_metadata())
        try:
            await wait_until(
                lambda: (
                    (s := store.get("media")) is not None
                    and s.data is not None
                    and bool(s.data["available"])
                ),
                1.0,
            )
            bus.kill()
            with pytest.raises(SourceFailure) as info:
                await asyncio.wait_for(task, 2.0)
        finally:
            await handle.quit()
    assert info.value.kind == ErrorKind.UNAVAILABLE
    assert info.value.message == "DBus: rozłączono szynę sesji"


async def test_missing_bus_socket_is_source_failure() -> None:
    clock = SystemClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    source = MediaSource(
        CONFIG, LinuxMediaControl(bus_address="unix:path=/nonexistent/zerknij-media-bus")
    )
    supervisor.add(source)
    with pytest.raises(SourceFailure) as info:
        await asyncio.wait_for(source.run(SourceContext(supervisor, "media")), 2.0)
    assert info.value.kind == ErrorKind.UNAVAILABLE
    assert info.value.message == "DBus: brak szyny sesji"


async def test_cancel_closes_the_connection(private_bus: str) -> None:
    clock = SystemClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    control = LinuxMediaControl(bus_address=private_bus)
    source = MediaSource(CONFIG, control)
    supervisor.add(source)
    task = asyncio.create_task(source.run(SourceContext(supervisor, "media")))
    await wait_until(lambda: (s := store.get("media")) is not None and s.data is not None, 1.0)
    bus = watch_bus(control)
    assert bus is not None
    unique_name = bus.unique_name
    assert unique_name is not None
    observer = await MessageBus(bus_address=private_bus).connect()
    try:
        assert await name_has_owner(observer, unique_name)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        for _ in range(100):  # the bus notices the socket closing after a moment
            if not await name_has_owner(observer, unique_name):
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("połączenie źródła nadal jest na szynie")
    finally:
        observer.disconnect()
    with pytest.raises(ActionError) as info:
        await source.command("PlayPause")
    assert info.value.code == "unavailable"


async def test_read_error_is_retried_without_a_new_signal(
    running: Running, players: ExportPlayer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_module, "RETRY_AFTER_ERROR_S", 0.1)
    handle = await players(status="Playing", metadata=track_metadata())
    await wait_until(lambda: running.has(PLAYING), timeout=1.0)
    handle.player.fail_reads_with = "org.example.Error.Broken"
    handle.player.set(status="Paused")
    await wait_until(
        lambda: (s := running.state()) is not None and s.status == TopicStatus.STALE, 2.0
    )
    handle.player.fail_reads_with = None  # without a signal: the retry saves it
    await wait_until(lambda: running.has({**PLAYING, "status": "paused"}), timeout=2.0)
