"""Pure logic of the Windows media control (`media_logic`), tested on both systems."""

import hashlib

import pytest

from zerknij.platform.media import LOCAL_ART_PREFIX, Track
from zerknij.platform.windows import media_logic


def test_status_mapping() -> None:
    assert media_logic.status(4) == "playing"
    assert media_logic.status(5) == "paused"
    for stopped in (0, 1, 2, 3):  # Closed, Opened, Changing, Stopped
        assert media_logic.status(stopped) == "stopped"
    assert media_logic.status(99) == "stopped"


@pytest.mark.parametrize(
    "app_id",
    [
        "Spotify.exe",
        "spotify.EXE",
        "Spotify",
        "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify",
        "spotifyab.spotifymusic_zpdnekdrzrea0!SPOTIFY",
    ],
)
def test_matches_desktop_and_store_spotify(app_id: str) -> None:
    assert media_logic.matches_player(app_id, "spotify")
    assert media_logic.matches_player(app_id, "Spotify")


@pytest.mark.parametrize(
    "app_id",
    [
        "chrome.exe",
        "Chrome",
        "SpotifyHelper.exe",
        "Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic",
        "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify2",
        "",
    ],
)
def test_does_not_match_other_players(app_id: str) -> None:
    assert not media_logic.matches_player(app_id, "spotify")


def test_pick_first_matching_session() -> None:
    ids = ["chrome.exe", "Spotify.exe", "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"]
    assert media_logic.pick_session(ids, "spotify") == 1
    assert media_logic.pick_session(ids, "vlc") is None
    assert media_logic.pick_session([], "spotify") is None


def test_empty_fields_become_none() -> None:
    assert media_logic.track("", "", "", None) == Track(None, None, None, None)
    assert media_logic.track("  \n ", "\t", "", "") == Track(None, None, None, None)
    assert media_logic.track("T", "A", "B", "abc") == Track("T", "A", "B", f"{LOCAL_ART_PREFIX}abc")
    assert LOCAL_ART_PREFIX == "zerknij-art:"


def test_long_text_is_previewed() -> None:
    title = media_logic.track("x" * 500, "", "", None).title
    assert title is not None and len(title) == 140 and title.endswith("…")


def test_art_id_is_stable_and_short() -> None:
    data = b"\xff\xd8\xff" + b"cover" * 100
    first = media_logic.art_id(data)
    assert first == media_logic.art_id(data)
    assert first == hashlib.sha256(data).hexdigest()[:16]
    assert len(first) == 16
    assert media_logic.art_id(data + b"x") != first


def test_command_methods() -> None:
    assert media_logic.COMMAND_METHODS == {
        "PlayPause": "try_toggle_play_pause_async",
        "Next": "try_skip_next_async",
        "Previous": "try_skip_previous_async",
    }
