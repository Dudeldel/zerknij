"""`media` source without DBus: a fake `MediaControl` feeds the readings."""

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

import pytest

from tests.helpers.wait import wait_until
from zerknij.core.actions import ActionError
from zerknij.core.clock import SystemClock
from zerknij.core.db import Database
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus
from zerknij.core.store import StateStore
from zerknij.core.supervisor import SourceContext, Supervisor
from zerknij.core.topics import ErrorKind, TopicStatus
from zerknij.modules.media import source as media_module
from zerknij.modules.media.config import MediaConfig
from zerknij.modules.media.source import MediaData, MediaSource, unavailable_data
from zerknij.platform.media import MediaCommand, MediaControl, MediaError, MediaReading, Track

CONFIG = MediaConfig(player="testplayer")
TRACK = Track(title="Tytuł", artist="A, B", album="Album", art_url="https://i.example.invalid/a")

Sink = Callable[[MediaReading | MediaError], None]


@dataclass
class FakeMedia:
    """Hands the sink of the latest `watch` to the test; `end` makes that watch raise."""

    sink: Sink | None = None
    watches: list[str] = field(default_factory=list)
    commands: list[tuple[str, MediaCommand]] = field(default_factory=list)
    command_error: MediaError | None = None
    end: asyncio.Future[None] | None = None

    async def watch(self, player: str, sink: Sink) -> None:
        self.watches.append(player)
        self.end = asyncio.get_running_loop().create_future()
        self.sink = sink
        try:
            await self.end
        finally:
            self.sink = None

    async def command(self, player: str, command: MediaCommand) -> None:
        self.commands.append((player, command))
        if self.command_error is not None:
            raise self.command_error

    async def player_running(self, player: str) -> bool:
        return True

    def send(self, reading: MediaReading | MediaError) -> None:
        assert self.sink is not None
        self.sink(reading)


@dataclass
class Running:
    store: StateStore
    source: MediaSource
    media: FakeMedia

    def state_is(self, status: TopicStatus, data: MediaData) -> bool:
        state = self.store.get("media")
        return state is not None and state.status == status and state.data == data.model_dump()


@pytest.fixture
async def running() -> AsyncIterator[Running]:
    clock = SystemClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    media = FakeMedia()
    source = MediaSource(CONFIG, media)
    supervisor.add(source)
    supervisor.start()
    try:
        await wait_until(lambda: media.sink is not None)
        yield Running(store, source, media)
    finally:
        await supervisor.stop()


PLAYING = MediaData(
    available=True,
    player="testplayer",
    status="playing",
    title="Tytuł",
    artist="A, B",
    album="Album",
    art_url="https://i.example.invalid/a",
)


def test_fake_media_satisfies_the_protocol() -> None:
    media: MediaControl = FakeMedia()
    assert MediaSource(CONFIG, media).player == "testplayer"


async def test_watches_the_configured_player(running: Running) -> None:
    assert running.media.watches == ["testplayer"]


async def test_reading_is_published_as_media_data(running: Running) -> None:
    running.media.send(("playing", TRACK))
    assert running.state_is(TopicStatus.OK, PLAYING)


async def test_none_is_published_as_unavailable_data(running: Running) -> None:
    running.media.send(("playing", TRACK))
    running.media.send(None)
    assert running.state_is(TopicStatus.OK, unavailable_data("testplayer"))


async def test_media_error_reading_is_a_topic_error(running: Running) -> None:
    running.media.send(("playing", TRACK))
    running.media.send(MediaError("MPRIS: org.example.Error.Broken"))
    state = running.store.get("media")
    assert state is not None and state.status == TopicStatus.STALE
    assert state.error is not None
    assert state.error.kind == ErrorKind.UNAVAILABLE
    assert state.error.message == "MPRIS: org.example.Error.Broken"
    running.media.send(("playing", TRACK))  # the same data after an error is published again
    assert running.state_is(TopicStatus.OK, PLAYING)
    assert running.media.watches == ["testplayer"]


async def test_error_without_a_new_reading_restarts_the_watch(
    running: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_module, "RETRY_AFTER_ERROR_S", 0.05)
    running.media.send(MediaError("MPRIS: org.example.Error.Broken"))
    await wait_until(lambda: len(running.media.watches) == 2 and running.media.sink is not None)
    running.media.send(("playing", TRACK))
    assert running.state_is(TopicStatus.OK, PLAYING)


async def test_commands_stay_available_across_a_watch_restart(
    running: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_module, "RETRY_AFTER_ERROR_S", 0.05)
    running.media.send(MediaError("MPRIS: org.example.Error.Broken"))
    await wait_until(lambda: len(running.media.watches) == 2 and running.media.sink is not None)
    await running.source.command("PlayPause")  # before the new watch's first reading
    assert running.media.commands == [("testplayer", "PlayPause")]


async def test_reading_after_an_error_cancels_the_retry(
    running: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media_module, "RETRY_AFTER_ERROR_S", 0.05)
    running.media.send(MediaError("MPRIS: org.example.Error.Broken"))
    running.media.send(("playing", TRACK))
    await asyncio.sleep(0.2)
    assert running.media.watches == ["testplayer"]


async def test_watch_error_ends_run_with_source_failure() -> None:
    clock = SystemClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    media = FakeMedia()
    source = MediaSource(CONFIG, media)
    supervisor.add(source)
    task = asyncio.create_task(source.run(SourceContext(supervisor, "media")))
    await wait_until(lambda: media.end is not None)
    assert media.end is not None
    media.end.set_exception(MediaError("DBus: rozłączono szynę sesji"))
    with pytest.raises(SourceFailure) as info:
        await asyncio.wait_for(task, 1.0)
    assert info.value.kind == ErrorKind.UNAVAILABLE
    assert info.value.message == "DBus: rozłączono szynę sesji"


async def test_watch_ending_without_error_is_internal_failure() -> None:
    clock = SystemClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    media = FakeMedia()
    source = MediaSource(CONFIG, media)
    supervisor.add(source)
    task = asyncio.create_task(source.run(SourceContext(supervisor, "media")))
    await wait_until(lambda: media.end is not None)
    assert media.end is not None
    media.end.set_result(None)
    with pytest.raises(SourceFailure) as info:
        await asyncio.wait_for(task, 1.0)
    assert info.value.kind == ErrorKind.INTERNAL


async def test_command_goes_to_the_capability(running: Running) -> None:
    running.media.send(("paused", TRACK))
    await running.source.command("Next")
    assert running.media.commands == [("testplayer", "Next")]


async def test_command_error_is_action_error(running: Running) -> None:
    running.media.send(("paused", TRACK))
    running.media.command_error = MediaError("org.example.Error.Broken")
    with pytest.raises(ActionError) as info:
        await running.source.command("PlayPause")
    assert info.value.code == "failed"
    assert info.value.message == "media: org.example.Error.Broken"


async def test_command_without_player_is_unavailable(running: Running) -> None:
    running.media.send(None)
    with pytest.raises(ActionError) as info:
        await running.source.command("PlayPause")
    assert info.value.code == "unavailable"
    assert info.value.message == "Odtwarzacz testplayer nie działa"
    assert running.media.commands == []


async def test_command_before_run_is_unavailable() -> None:
    with pytest.raises(ActionError) as info:
        await MediaSource(CONFIG, FakeMedia()).command("PlayPause")
    assert info.value.code == "unavailable"
