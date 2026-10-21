"""`doctor` line of the media module: whether the configured player is running."""

from zerknij.core.checks import Check
from zerknij.core.modules import DoctorCheck
from zerknij.modules.media.config import MediaConfig
from zerknij.platform.base import Capability
from zerknij.platform.media import MediaControl, MediaError


async def check_media(config: MediaConfig, media: MediaControl | None) -> Check:
    """Whether the player from `media.player` is running (2 s limit)."""
    name = f"media ({config.player})"
    # The loader guarantees the capability; the branch stays for direct callers and tests.
    if media is None:
        return Check(name, False, f"Brak {Capability.MediaControl} na tej platformie")
    try:
        running = await media.player_running(config.player)
    except MediaError as exc:
        # Built from constants by the platform (spec: Windows plan, notes item 19).
        return Check(name, False, exc.message)
    if not running:
        return Check(name, True, "odtwarzacz nie działa (temat media: available false)")
    return Check(name, True, "odtwarzacz działa")


def media_checks(config: MediaConfig, media: MediaControl) -> list[DoctorCheck]:
    async def player() -> list[Check]:
        return [await check_media(config, media)]

    return [player]
