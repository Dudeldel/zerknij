"""`doctor` line of the media module: whether the configured player is running."""

from zerknij.core.checks import Check
from zerknij.core.modules import DoctorCheck
from zerknij.modules.media.config import MediaConfig
from zerknij.platform.base import Capability
from zerknij.platform.media import MediaControl, MediaError

NO_SESSION_BUS = "brak szyny sesji DBus"


async def check_media(config: MediaConfig, media: MediaControl | None) -> Check:
    """Whether the player from `media.player` is running (2 s limit)."""
    name = f"media ({config.player})"
    # The loader guarantees the capability; the branch stays for direct callers and tests.
    if media is None:
        return Check.plain(name, False, f"Brak {Capability.MediaControl} na tej platformie")
    try:
        running = await media.player_running(config.player)
    except MediaError:
        return Check.plain(name, False, NO_SESSION_BUS)
    if not running:
        return Check.plain(name, True, "odtwarzacz nie działa (temat media: available false)")
    return Check.plain(name, True, "odtwarzacz działa")


def media_checks(config: MediaConfig, media: MediaControl) -> list[DoctorCheck]:
    async def player() -> list[Check]:
        return [await check_media(config, media)]

    return [player]
