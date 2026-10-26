"""Media control on Windows (`WindowsMediaControl`) on a fake SMTC session manager.

The fakes stand in for `GlobalSystemMediaTransportControlsSessionManager`, its sessions, their
media properties and the thumbnail stream; their `*_async` methods are coroutines, awaited like
WinRT async operations.
"""

import asyncio
import itertools
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest

from zerknij.platform.media import LOCAL_ART_PREFIX, MediaControl, MediaError, MediaReading, Track
from zerknij.platform.windows import media_logic
from zerknij.platform.windows.media import ART_READ_MAX, WindowsMediaControl

pytestmark = pytest.mark.windows_only

SPOTIFY = "Spotify"
SPOTIFY_ID = "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"
CHROME_ID = "Chrome"
PLAYING, PAUSED = 4, 5
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
JPEG = b"\xff\xd8\xff\xe0" + b"jpeg" * 100
SECRET_TITLE = "Tajny tytuł"
WAIT_S = 2.0


class FakeEvent:
    """A WinRT event: `add` returns a token, `remove` takes it, `fire` calls every handler."""

    def __init__(self) -> None:
        self.handlers: dict[int, Callable[[Any, Any], None]] = {}
        self._tokens = itertools.count(1)

    def add(self, handler: Callable[[Any, Any], None]) -> int:
        token = next(self._tokens)
        self.handlers[token] = handler
        return token

    def remove(self, token: int) -> None:
        del self.handlers[token]

    def fire(self) -> None:
        for handler in list(self.handlers.values()):
            handler(None, None)


class FakeStream:
    def __init__(self, data: bytes, content_type: str) -> None:
        self.size = len(data)
        self.content_type = content_type
        self._data = data
        self._pos = 0
        self.closed = False

    async def read_async(self, buffer: Any, count: int, options: Any) -> bytes:
        # Gives at most half the asked bytes at a time, so the adapter has to read in a loop.
        chunk = self._data[self._pos : self._pos + max(1, count // 2)]
        self._pos += len(chunk)
        return chunk

    def close(self) -> None:
        self.closed = True


class FakeThumbnail:
    def __init__(self, data: bytes, content_type: str = "image/png") -> None:
        self.data = data
        self.content_type = content_type
        self.error: Exception | None = None
        self.streams: list[FakeStream] = []

    async def open_read_async(self) -> FakeStream:
        if self.error is not None:
            raise self.error
        stream = FakeStream(self.data, self.content_type)
        self.streams.append(stream)
        return stream


@dataclass
class FakeProperties:
    title: str = ""
    artist: str = ""
    album_title: str = ""
    thumbnail: FakeThumbnail | None = None


@dataclass
class FakePlaybackInfo:
    playback_status: int


@dataclass
class FakeSession:
    source_app_user_model_id: str
    properties: FakeProperties = field(default_factory=FakeProperties)
    status: int = PLAYING
    accept: bool = True
    read_error: Exception | None = None
    commands: list[str] = field(default_factory=list)
    media_properties_changed: FakeEvent = field(default_factory=FakeEvent)
    playback_info_changed: FakeEvent = field(default_factory=FakeEvent)

    def add_media_properties_changed(self, handler: Callable[[Any, Any], None]) -> int:
        return self.media_properties_changed.add(handler)

    def remove_media_properties_changed(self, token: int) -> None:
        self.media_properties_changed.remove(token)

    def add_playback_info_changed(self, handler: Callable[[Any, Any], None]) -> int:
        return self.playback_info_changed.add(handler)

    def remove_playback_info_changed(self, token: int) -> None:
        self.playback_info_changed.remove(token)

    async def try_get_media_properties_async(self) -> FakeProperties:
        if self.read_error is not None:
            raise self.read_error
        return self.properties

    def get_playback_info(self) -> FakePlaybackInfo:
        return FakePlaybackInfo(self.status)

    async def _command(self, name: str) -> bool:
        self.commands.append(name)
        return self.accept

    async def try_toggle_play_pause_async(self) -> bool:
        return await self._command("try_toggle_play_pause_async")

    async def try_skip_next_async(self) -> bool:
        return await self._command("try_skip_next_async")

    async def try_skip_previous_async(self) -> bool:
        return await self._command("try_skip_previous_async")


@dataclass
class FakeManager:
    sessions: list[FakeSession] = field(default_factory=list)
    error: Exception | None = None
    sessions_changed: FakeEvent = field(default_factory=FakeEvent)

    def get_sessions(self) -> list[FakeSession]:
        if self.error is not None:
            raise self.error
        return list(self.sessions)

    def add_sessions_changed(self, handler: Callable[[Any, Any], None]) -> int:
        return self.sessions_changed.add(handler)

    def remove_sessions_changed(self, token: int) -> None:
        self.sessions_changed.remove(token)


def spotify(
    title: str = "Tytuł", status: int = PLAYING, thumbnail: FakeThumbnail | None = None
) -> FakeSession:
    return FakeSession(
        SPOTIFY_ID,
        FakeProperties(title=title, artist="Artysta", album_title="Album", thumbnail=thumbnail),
        status=status,
    )


def make(manager: FakeManager) -> WindowsMediaControl:
    async def request_manager() -> FakeManager:
        return manager

    return WindowsMediaControl(request_manager=request_manager)


class Watch:
    """A running `watch` with the readings its sink got (and the threads it got them on)."""

    def __init__(self, media: WindowsMediaControl, player: str = SPOTIFY) -> None:
        self.readings: list[MediaReading | MediaError] = []
        self.threads: list[int] = []
        self._changed = asyncio.Event()
        self.task = asyncio.create_task(media.watch(player, self._sink))

    def _sink(self, reading: MediaReading | MediaError) -> None:
        self.readings.append(reading)
        self.threads.append(threading.get_ident())
        self._changed.set()

    async def until(self, count: int) -> None:
        async with asyncio.timeout(WAIT_S):
            while len(self.readings) < count:
                self._changed.clear()
                await self._changed.wait()

    async def settle(self) -> None:
        for _ in range(20):
            await asyncio.sleep(0)

    async def stop(self) -> None:
        self.task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await self.task


def reading(status: str, title: str = "Tytuł", art_url: str | None = None) -> MediaReading:
    return (
        status,  # type: ignore[return-value]
        Track(title=title, artist="Artysta", album="Album", art_url=art_url),
    )


def all_handlers(manager: FakeManager) -> int:
    count = len(manager.sessions_changed.handlers)
    for session in manager.sessions:
        count += len(session.media_properties_changed.handlers)
        count += len(session.playback_info_changed.handlers)
    return count


async def test_watch_reports_initial_and_changes() -> None:
    session = spotify()
    manager = FakeManager([session])
    watch = Watch(make(manager))
    await watch.until(1)
    assert watch.readings == [reading("playing")]

    session.status = PAUSED
    session.playback_info_changed.fire()
    await watch.until(2)
    assert watch.readings[1] == reading("paused")

    session.properties = FakeProperties(title="Następny", artist="Artysta", album_title="Album")
    session.media_properties_changed.fire()
    await watch.until(3)
    assert watch.readings[2] == reading("paused", title="Następny")

    await watch.stop()
    assert all_handlers(manager) == 0  # cancelling unsubscribes everything


async def test_other_players_ignored() -> None:
    chrome = FakeSession(CHROME_ID, FakeProperties(title="Wideo"), status=PLAYING)
    session = spotify(status=PAUSED)
    manager = FakeManager([chrome, session])
    watch = Watch(make(manager))
    await watch.until(1)
    assert watch.readings == [reading("paused")]
    # The other player's session is never subscribed to, so its changes never reach the sink.
    assert chrome.media_properties_changed.handlers == {}
    assert chrome.playback_info_changed.handlers == {}
    chrome.status = PAUSED
    chrome.media_properties_changed.fire()
    chrome.playback_info_changed.fire()
    await watch.settle()
    assert len(watch.readings) == 1
    await watch.stop()


async def test_no_session_reports_none() -> None:
    manager = FakeManager([FakeSession(CHROME_ID)])
    watch = Watch(make(manager))
    await watch.until(1)
    assert watch.readings == [None]

    # Spotify starts: `sessions_changed` subscribes to its session and reads it.
    session = spotify()
    manager.sessions.append(session)
    manager.sessions_changed.fire()
    await watch.until(2)
    assert watch.readings[1] == reading("playing")
    assert len(session.playback_info_changed.handlers) == 1

    # Spotify closes: none again, and its handlers are removed.
    manager.sessions.remove(session)
    manager.sessions_changed.fire()
    await watch.until(3)
    assert watch.readings[2] is None
    assert session.playback_info_changed.handlers == {}
    assert session.media_properties_changed.handlers == {}
    await watch.stop()


async def test_thumbnail_becomes_local_art() -> None:
    thumbnail = FakeThumbnail(PNG, "image/png")
    media = make(FakeManager([spotify(thumbnail=thumbnail)]))
    watch = Watch(media)
    await watch.until(1)
    art_url = f"{LOCAL_ART_PREFIX}{media_logic.art_id(PNG)}"
    assert watch.readings == [reading("playing", art_url=art_url)]
    assert await media.art(art_url) == (PNG, "image/png")
    assert all(stream.closed for stream in thumbnail.streams)
    await watch.stop()


async def test_thumbnail_too_large_or_unreadable_is_no_art() -> None:
    big = FakeThumbnail(b"x" * (ART_READ_MAX + 1))
    session = spotify(thumbnail=big)
    manager = FakeManager([session])
    watch = Watch(make(manager))
    await watch.until(1)
    assert watch.readings == [reading("playing")]

    broken = FakeThumbnail(PNG)
    broken.error = OSError("thumbnail")
    session.properties = FakeProperties("Tytuł", "Artysta", "Album", thumbnail=broken)
    session.media_properties_changed.fire()
    await watch.until(2)
    assert watch.readings[1] == reading("playing")
    await watch.stop()


async def test_art_returns_current_bytes_only() -> None:
    session = spotify(thumbnail=FakeThumbnail(PNG, "image/png"))
    media = make(FakeManager([session]))
    watch = Watch(media)
    await watch.until(1)
    old_url = f"{LOCAL_ART_PREFIX}{media_logic.art_id(PNG)}"

    session.properties = FakeProperties(
        "Następny", "Artysta", "Album", thumbnail=FakeThumbnail(JPEG, "image/jpeg")
    )
    session.media_properties_changed.fire()
    await watch.until(2)
    new_url = f"{LOCAL_ART_PREFIX}{media_logic.art_id(JPEG)}"
    assert watch.readings[1] == reading("playing", title="Następny", art_url=new_url)
    assert await media.art(new_url) == (JPEG, "image/jpeg")
    for stale in (old_url, f"{LOCAL_ART_PREFIX}0000", "https://example.com/a.png"):
        with pytest.raises(MediaError) as caught:
            await media.art(stale)
        assert caught.value.message == "Okładka: nieaktualna"

    # A track without a thumbnail drops the held art.
    session.properties = FakeProperties("Bez okładki", "Artysta", "Album")
    session.media_properties_changed.fire()
    await watch.until(3)
    with pytest.raises(MediaError):
        await media.art(new_url)
    await watch.stop()


async def test_art_before_any_reading_is_stale() -> None:
    with pytest.raises(MediaError, match="Okładka: nieaktualna"):
        await make(FakeManager()).art(f"{LOCAL_ART_PREFIX}abc")


async def test_commands_map_and_rejection() -> None:
    session = spotify()
    chrome = FakeSession(CHROME_ID)
    media = make(FakeManager([chrome, session]))
    await media.command(SPOTIFY, "PlayPause")
    await media.command(SPOTIFY, "Next")
    await media.command(SPOTIFY, "Previous")
    assert session.commands == [
        "try_toggle_play_pause_async",
        "try_skip_next_async",
        "try_skip_previous_async",
    ]
    assert chrome.commands == []

    session.accept = False
    with pytest.raises(MediaError) as caught:
        await media.command(SPOTIFY, "Next")
    assert caught.value.message == "SMTC: odtwarzacz odrzucił polecenie"


async def test_command_without_session_or_on_error() -> None:
    manager = FakeManager([FakeSession(CHROME_ID)])
    media = make(manager)
    with pytest.raises(MediaError, match="SMTC: odtwarzacz nie działa"):
        await media.command(SPOTIFY, "PlayPause")
    manager.error = OSError("broken")
    with pytest.raises(MediaError) as caught:
        await media.command(SPOTIFY, "PlayPause")
    assert caught.value.message == "SMTC: OSError"


async def test_handler_from_other_thread_reaches_loop() -> None:
    session = spotify()
    watch = Watch(make(FakeManager([session])))
    await watch.until(1)
    session.status = PAUSED
    # WinRT calls handlers on its pool threads: the change has to hop to the loop thread.
    thread = threading.Thread(target=session.playback_info_changed.fire)
    thread.start()
    thread.join()
    await watch.until(2)
    assert watch.readings[1] == reading("paused")
    assert set(watch.threads) == {threading.get_ident()}
    await watch.stop()


async def test_player_running() -> None:
    manager = FakeManager([FakeSession(CHROME_ID)])
    media = make(manager)
    assert await media.player_running(SPOTIFY) is False
    manager.sessions.append(spotify())
    assert await media.player_running(SPOTIFY) is True
    manager.error = OSError("broken")
    with pytest.raises(MediaError) as caught:
        await media.player_running(SPOTIFY)
    assert caught.value.message == "SMTC: OSError"


async def test_manager_failure_raises_media_error() -> None:
    async def request_manager() -> FakeManager:
        raise OSError("no manager")

    media = WindowsMediaControl(request_manager=request_manager)
    with pytest.raises(MediaError) as caught:
        await media.watch(SPOTIFY, lambda _reading: None)
    assert caught.value.message == "SMTC: OSError"
    with pytest.raises(MediaError, match="SMTC: OSError"):
        await media.player_running(SPOTIFY)


async def test_session_listing_failure_ends_the_watch() -> None:
    manager = FakeManager([spotify()])
    watch = Watch(make(manager))
    await watch.until(1)
    manager.error = RuntimeError("lost")
    manager.sessions_changed.fire()
    with pytest.raises(MediaError) as caught:
        async with asyncio.timeout(WAIT_S):
            await watch.task
    assert caught.value.message == "SMTC: RuntimeError"
    manager.error = None
    assert all_handlers(manager) == 0


async def test_read_failure_goes_to_sink_without_content() -> None:
    session = spotify(title=SECRET_TITLE)
    watch = Watch(make(FakeManager([session])))
    await watch.until(1)
    session.read_error = OSError(SECRET_TITLE)
    session.media_properties_changed.fire()
    await watch.until(2)
    error = watch.readings[1]
    assert isinstance(error, MediaError)
    assert error.message == "SMTC: OSError"
    assert SECRET_TITLE not in str(error)

    # The watch goes on: the next change reads again.
    session.read_error = None
    session.playback_info_changed.fire()
    await watch.until(3)
    assert watch.readings[2] == reading("playing", title=SECRET_TITLE)
    await watch.stop()


def test_is_a_media_control() -> None:
    media: MediaControl = make(FakeManager())
    assert isinstance(media, WindowsMediaControl)
