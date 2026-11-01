"""Windows media control (SMTC) without WinRT: status, player matching and track mapping, tested
on every system.

Track titles, artists and albums are content: nothing here logs them or builds messages from
them.
"""

import hashlib
from collections.abc import Sequence

from zerknij.core.preview import preview
from zerknij.platform.media import LOCAL_ART_PREFIX, MediaCommand, MediaStatus, Track

ART_ID_CHARS = 16
_EXE = ".exe"

# Method of `GlobalSystemMediaTransportControlsSession` for each command.
COMMAND_METHODS: dict[MediaCommand, str] = {
    "PlayPause": "try_toggle_play_pause_async",
    "Next": "try_skip_next_async",
    "Previous": "try_skip_previous_async",
}

# `GlobalSystemMediaTransportControlsSessionPlaybackStatus`: 0 Closed, 1 Opened, 2 Changing,
# 3 Stopped, 4 Playing, 5 Paused.
_PLAYING = 4
_PAUSED = 5


def status(playback_status: int) -> MediaStatus:
    if playback_status == _PLAYING:
        return "playing"
    if playback_status == _PAUSED:
        return "paused"
    return "stopped"


def _without_exe(name: str) -> str:
    return name[: -len(_EXE)] if name.lower().endswith(_EXE) else name


def matches_player(app_id: str, player: str) -> bool:
    """Whether a session's `source_app_user_model_id` belongs to `player` (case-insensitive).

    The desktop app has an executable name (`Spotify.exe`), the Store app a package family and an
    app id after `!` (`SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify`).
    """
    wanted = player.casefold()
    if not wanted:
        return False
    candidates = (app_id, _without_exe(app_id), app_id.rpartition("!")[2] if "!" in app_id else "")
    return any(candidate.casefold() == wanted for candidate in candidates)


def pick_session(app_ids: Sequence[str], player: str) -> int | None:
    """Index of the first session of `player`."""
    for index, app_id in enumerate(app_ids):
        if matches_player(app_id, player):
            return index
    return None


def _text(value: str) -> str | None:
    return preview(value) or None


def track(title: str, artist: str, album: str, art_id: str | None) -> Track:
    """Empty fields are `None`; art the platform holds is addressed as `LOCAL_ART_PREFIX` + id."""
    return Track(
        title=_text(title),
        artist=_text(artist),
        album=_text(album),
        art_url=f"{LOCAL_ART_PREFIX}{art_id}" if art_id else None,
    )


def art_id(data: bytes) -> str:
    """A short stable id of the art bytes: changes when the cover changes."""
    return hashlib.sha256(data).hexdigest()[:ART_ID_CHARS]
