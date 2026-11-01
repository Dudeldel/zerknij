"""Media control on Windows: the System Media Transport Controls (SMTC), `WindowsMediaControl`.

`watch` subscribes to the session manager's `sessions_changed` and to `media_properties_changed`
and `playback_info_changed` of the player's session (`media_logic.pick_session`), so changes of
other players (a browser) never trigger a read. WinRT calls the handlers on its pool threads; they
only hop to the event loop (`call_soon_threadsafe`), and every WinRT call and every `sink` call
happens on the loop thread. Each change reads the properties, the playback info and the thumbnail
(at most `ART_READ_MAX` bytes), which becomes platform-held art (`LOCAL_ART_PREFIX` + its id).

Track titles, artists and albums are content (§6): they are not logged, and error messages are
built only from constants and the exception's class name.
"""

import sys

assert sys.platform == "win32"

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import structlog
from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionManager as SessionManager,
)
from winrt.windows.storage.streams import Buffer, InputStreamOptions

from zerknij.platform.media import (
    LOCAL_ART_PREFIX,
    MediaCommand,
    MediaError,
    MediaReading,
    MediaStatus,
    Track,
)
from zerknij.platform.windows import media_logic

log = structlog.get_logger(__name__)

ART_READ_MAX = 2 * 1024 * 1024

REJECTED = "SMTC: odtwarzacz odrzucił polecenie"
NOT_RUNNING = "SMTC: odtwarzacz nie działa"
STALE_ART = "Okładka: nieaktualna"

Sink = Callable[[MediaReading | MediaError], None]


def _error(exc: BaseException) -> MediaError:
    """Only the exception's class: its text may carry player data."""
    return MediaError(f"SMTC: {type(exc).__name__}")


def _quietly(remove: Callable[[Any], None], token: Any) -> None:
    """Unsubscribing from a session that is already gone must not hide the watch's outcome."""
    try:
        remove(token)
    except Exception:
        pass


@dataclass
class _Watch:
    """State of one `watch`: the subscribed session and the wake-ups from the WinRT handlers."""

    loop: asyncio.AbstractEventLoop
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    # The session list changed (or the watch has just started): pick and subscribe again.
    sessions_changed: bool = True
    session: Any = None
    tokens: tuple[Any, Any] | None = None

    def _hop(self, callback: Callable[[], None]) -> None:
        """From a WinRT pool thread to the loop thread."""
        try:
            self.loop.call_soon_threadsafe(callback)
        except RuntimeError:
            pass  # the loop is closed: the watch is over

    def on_sessions_changed(self, _sender: Any, _args: Any) -> None:
        self._hop(self._mark_sessions_changed)

    def on_session_changed(self, _sender: Any, _args: Any) -> None:
        self._hop(self.wake.set)

    def _mark_sessions_changed(self) -> None:
        self.sessions_changed = True
        self.wake.set()

    def subscribe(self, session: Any) -> None:
        self.unsubscribe()
        if session is None:
            return
        properties = session.add_media_properties_changed(self.on_session_changed)
        try:
            playback = session.add_playback_info_changed(self.on_session_changed)
        except BaseException:
            _quietly(session.remove_media_properties_changed, properties)
            raise
        self.session = session
        self.tokens = (properties, playback)

    def unsubscribe(self) -> None:
        session, tokens = self.session, self.tokens
        self.session = None
        self.tokens = None
        if session is not None and tokens is not None:
            _quietly(session.remove_media_properties_changed, tokens[0])
            _quietly(session.remove_playback_info_changed, tokens[1])


class WindowsMediaControl:
    """`MediaControl` over SMTC; `request_manager` is a test seam (the real session manager)."""

    def __init__(
        self,
        *,
        request_manager: Callable[[], Awaitable[Any]] = SessionManager.request_async,
    ) -> None:
        self._request_manager = request_manager
        # The art of the last reading: (id, bytes, content type).
        self._art: tuple[str, bytes, str] | None = None

    async def watch(self, player: str, sink: Sink) -> None:
        state = _Watch(asyncio.get_running_loop())
        try:
            manager = await self._request_manager()
            token = manager.add_sessions_changed(state.on_sessions_changed)
        except Exception as exc:
            raise _error(exc) from None
        state.wake.set()  # the first read (or reporting that no session matches)
        try:
            while True:
                await state.wake.wait()
                state.wake.clear()
                if state.sessions_changed:
                    state.sessions_changed = False
                    try:
                        state.subscribe(_pick(manager.get_sessions(), player))
                    except Exception as exc:
                        raise _error(exc) from None
                await self._refresh(state.session, sink)
        finally:
            state.unsubscribe()
            _quietly(manager.remove_sessions_changed, token)

    async def command(self, player: str, command: MediaCommand) -> None:
        session = await self._session(player)
        if session is None:
            raise MediaError(NOT_RUNNING)
        try:
            accepted = await getattr(session, media_logic.COMMAND_METHODS[command])()
        except Exception as exc:
            raise _error(exc) from None
        if not accepted:
            raise MediaError(REJECTED)

    async def player_running(self, player: str) -> bool:
        return await self._session(player) is not None

    async def art(self, art_url: str) -> tuple[bytes, str]:
        held = self._art
        if held is None or art_url != f"{LOCAL_ART_PREFIX}{held[0]}":
            raise MediaError(STALE_ART)
        return held[1], held[2]

    async def _session(self, player: str) -> Any:
        """The player's session now, or None."""
        try:
            manager = await self._request_manager()
            return _pick(manager.get_sessions(), player)
        except Exception as exc:
            raise _error(exc) from None

    async def _refresh(self, session: Any, sink: Sink) -> None:
        """Reads the session and reports it; a failed read goes to `sink`, the watch goes on."""
        if session is None:
            self._art = None
            sink(None)
            return
        try:
            reading = await self._read(session)
        except Exception as exc:
            sink(_error(exc))
            return
        sink(reading)

    async def _read(self, session: Any) -> tuple[MediaStatus, Track]:
        properties = await session.try_get_media_properties_async()
        status = media_logic.status(int(session.get_playback_info().playback_status))
        if properties is None:
            self._art = None
            return status, media_logic.track("", "", "", None)
        art = await _thumbnail(properties.thumbnail)
        if art is None:
            self._art = None
            art_id = None
        else:
            art_id = media_logic.art_id(art[0])
            self._art = (art_id, art[0], art[1])
        track = media_logic.track(
            properties.title or "", properties.artist or "", properties.album_title or "", art_id
        )
        return status, track


def _pick(sessions: Any, player: str) -> Any:
    listed = list(sessions)
    index = media_logic.pick_session([s.source_app_user_model_id for s in listed], player)
    return None if index is None else listed[index]


async def _thumbnail(reference: Any) -> tuple[bytes, str] | None:
    """Bytes and content type of the thumbnail; None without one, over `ART_READ_MAX`, or on a
    failed read (the track is still shown, without art)."""
    if reference is None:
        return None
    try:
        stream = await reference.open_read_async()
        try:
            size = int(stream.size)
            if not 0 < size <= ART_READ_MAX:
                return None
            data = bytearray()
            while len(data) < size:
                buffer = Buffer(size - len(data))
                chunk = bytes(
                    await stream.read_async(buffer, buffer.capacity, InputStreamOptions.READ_AHEAD)
                )
                if not chunk:
                    return None  # a shorter stream than announced: no partial image
                data += chunk
            content_type = str(stream.content_type).strip().lower()
        finally:
            stream.close()
    except Exception as exc:
        log.info("media_art_unreadable", error=type(exc).__name__)
        return None
    return bytes(data), content_type
