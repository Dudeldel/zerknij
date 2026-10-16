"""The `media` config section."""

from pathlib import Path

import pytest

from tests.test_config_m7 import config_error, write
from zerknij.config import load_config
from zerknij.modules.media.config import MEDIA_SECTION


@pytest.mark.parametrize(
    "player", ['""', '"a b"', '"1abc"', '"a..b"', '"a."', '".a"', '"a/b"', '"' + "a" * 201 + '"']
)
def test_bad_player(tmp_path: Path, player: str) -> None:
    message = config_error(tmp_path, f"media:\n  player: {player}\n")
    assert "niepoprawna nazwa odtwarzacza MPRIS" in message
    assert "media.player" in message


@pytest.mark.parametrize("player", ["spotify", "vlc", "chromium.instance123", "_x-y", "a" * 200])
def test_good_player(tmp_path: Path, player: str) -> None:
    config = load_config(write(tmp_path, f"media:\n  player: {player}\n"))
    media = config.section(MEDIA_SECTION)
    assert media.bus_name == "org.mpris.MediaPlayer2." + player
