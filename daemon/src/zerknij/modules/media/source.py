"""`media` topic (spec §7.13): the player from the config, Spotify by default.

The platform's `MediaControl` watches the player; this source publishes its readings, turns a
failed read into a topic error and, when no reading follows the error, starts the watch again.
Titles, artists and albums are content (§6): they do not reach the logs or error messages.
"""

import asyncio

import structlog
from pydantic import BaseModel

from zerknij.core.actions import ActionError
from zerknij.core.errors import SourceFailure
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.core.topics import ErrorKind
from zerknij.modules.media.config import MediaConfig
from zerknij.platform.media import MediaCommand, MediaControl, MediaError, MediaReading, MediaStatus

log = structlog.get_logger(__name__)

# After a read error (e.g. a timeout) the player may not send any more signals.
RETRY_AFTER_ERROR_S = 5.0


class MediaData(BaseModel):
    available: bool
    player: str
    status: MediaStatus
    title: str | None
    artist: str | None
    album: str | None
    art_url: str | None


def unavailable_data(player: str) -> MediaData:
    return MediaData(
        available=False,
        player=player,
        status="stopped",
        title=None,
        artist=None,
        album=None,
        art_url=None,
    )


class MediaSource(EventSource):
    topic = "media"

    def __init__(self, config: MediaConfig, media: MediaControl) -> None:
        self._player = config.player
        self._media = media
        self._watching = False
        self._player_running = False
        self._restart = asyncio.Event()
        self._retry: asyncio.TimerHandle | None = None
        self._last: MediaData | None = None
        self._failed = False
        self._announced: bool | None = None

    @property
    def player(self) -> str:
        return self._player

    async def run(self, ctx: SourceContext) -> None:
        self._last = None
        self._failed = False
        self._announced = None
        # Not reset on a watch restart: the player still held its name at the error.
        self._player_running = False
        while True:
            self._restart = asyncio.Event()
            watch = asyncio.create_task(
                self._media.watch(self._player, lambda reading: self._on_reading(ctx, reading))
            )
            restart = asyncio.create_task(self._restart.wait())
            self._watching = True
            try:
                done, _ = await asyncio.wait({watch, restart}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                self._watching = False
                self._cancel_retry()
                for task in (watch, restart):
                    task.cancel()
                await asyncio.gather(watch, restart, return_exceptions=True)
            if watch in done:
                try:
                    watch.result()
                except MediaError as exc:
                    raise SourceFailure(ErrorKind.UNAVAILABLE, exc.message) from exc
                raise SourceFailure(ErrorKind.INTERNAL, "Obserwacja odtwarzacza zakończyła się")
            # No reading since the error: a new watch reads the player again.

    async def command(self, command: MediaCommand) -> None:
        """Command for the running player (`media.*` actions)."""
        if not (self._watching and self._player_running):
            raise ActionError("unavailable", f"Odtwarzacz {self._player} nie działa")
        try:
            await self._media.command(self._player, command)
        except MediaError as exc:
            raise ActionError("failed", f"media: {exc.message}") from exc

    def _on_reading(self, ctx: SourceContext, reading: MediaReading | MediaError) -> None:
        if isinstance(reading, MediaError):
            # The player still holds its name, only the read failed.
            self._player_running = True
            self._failed = True
            ctx.fail(ErrorKind.UNAVAILABLE, reading.message)
            self._cancel_retry()
            self._retry = asyncio.get_running_loop().call_later(
                RETRY_AFTER_ERROR_S, self._restart.set
            )
            return
        self._cancel_retry()
        if reading is None:
            self._player_running = False
            self._publish(ctx, unavailable_data(self._player))
            return
        self._player_running = True
        status, track = reading
        self._publish(
            ctx,
            MediaData(
                available=True,
                player=self._player,
                status=status,
                title=track.title,
                artist=track.artist,
                album=track.album,
                art_url=track.art_url,
            ),
        )

    def _cancel_retry(self) -> None:
        if self._retry is not None:
            self._retry.cancel()
            self._retry = None

    def _publish(self, ctx: SourceContext, data: MediaData) -> None:
        if data == self._last and not self._failed:
            return
        self._last = data
        self._failed = False
        ctx.publish(data)
        if data.available != self._announced:
            self._announced = data.available
            log.info("media_player_changed", available=data.available)
