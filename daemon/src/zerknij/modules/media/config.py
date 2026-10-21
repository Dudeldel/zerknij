"""The `media` config section: the MPRIS player the `media` topic watches."""

import re

from pydantic import field_validator

from zerknij.core.model import Strict, custom_error
from zerknij.core.sections import SecretsModel, SectionSpec

_PLAYER_RE = re.compile(r"[A-Za-z_-][A-Za-z0-9_-]*(\.[A-Za-z_-][A-Za-z0-9_-]*)*", re.ASCII)
_PLAYER_MAX = 200


class MediaConfig(Strict):
    """MPRIS player watched by the `media` topic (name without the bus prefix)."""

    player: str = "spotify"

    @field_validator("player")
    @classmethod
    def _check_player(cls, value: str) -> str:
        if len(value) > _PLAYER_MAX or _PLAYER_RE.fullmatch(value) is None:
            raise custom_error("media.error.player_name", "niepoprawna nazwa odtwarzacza MPRIS")
        return value

    @property
    def bus_name(self) -> str:
        return "org.mpris.MediaPlayer2." + self.player


MEDIA_SECTION: SectionSpec[MediaConfig, SecretsModel] = SectionSpec(
    id="media", model=MediaConfig, default_enabled=True
)
