"""Media player control (spec §7.13): state, track and play/pause/next/previous.

Track titles, artists and albums are content (§6): implementations do not log them and do not
build error messages from them.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

MediaStatus = Literal["playing", "paused", "stopped"]
MediaCommand = Literal["PlayPause", "Next", "Previous"]

# `Track.art_url` starting with this prefix names art the platform holds itself (bytes from
# `MediaControl.art`), not an address to fetch.
LOCAL_ART_PREFIX = "zerknij-art:"


@dataclass(frozen=True)
class Track:
    """`art_url` is an http(s) URL or `LOCAL_ART_PREFIX` + an id for art the platform holds."""

    title: str | None
    artist: str | None
    album: str | None
    art_url: str | None


# None: the player is not running.
MediaReading = tuple[MediaStatus, Track] | None


class MediaError(Exception):
    """A failed player call or a lost connection; the message is built only from constants (e.g.
    a DBus error name, not its text).
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class MediaControl(Protocol):
    async def watch(self, player: str, sink: Callable[[MediaReading | MediaError], None]) -> None:
        """Connects, reports the current reading, then every change; until cancelled.

        A failed read that leaves the connection usable goes to `sink` as a `MediaError` and the
        watch goes on (the next change reads again). Raises MediaError when the connection cannot
        be made or is lost.
        """
        ...

    async def command(self, player: str, command: MediaCommand) -> None:
        """Sends a command to the player; raises MediaError."""
        ...

    async def player_running(self, player: str) -> bool:
        """Whether the player is running now; raises MediaError."""
        ...

    async def art(self, art_url: str) -> tuple[bytes, str]:
        """Bytes and content type of platform-held art (`art_url` starts with `LOCAL_ART_PREFIX`);
        raises MediaError."""
        ...
