"""`doctor` line of the media module: whether the configured player is running."""

from zerknij.core.checks import Check
from zerknij.core.modules import DoctorCheck
from zerknij.modules.media.config import MediaConfig
from zerknij.platform.base import Capability
from zerknij.platform.media import MediaControl, MediaError


async def check_media(config: MediaConfig, media: MediaControl | None) -> Check:
    """Whether the player from `media.player` is running (2 s limit)."""
    name_params = {"player": config.player}
    # The loader guarantees the capability; the branch stays for direct callers and tests.
    if media is None:
        return Check(
            "media.check_name",
            False,
            "check.no_capability",
            {"capability": str(Capability.MediaControl)},
            name_params=name_params,
        )
    try:
        running = await media.player_running(config.player)
    except MediaError as exc:
        # Built from constants by the platform (spec: Windows plan, notes item 19).
        return Check(
            "media.check_name",
            False,
            "check.message",
            {"message": exc.message},
            name_params=name_params,
        )
    if not running:
        return Check("media.check_name", True, "media.check.not_running", name_params=name_params)
    return Check("media.check_name", True, "media.check.running", name_params=name_params)


def media_checks(config: MediaConfig, media: MediaControl) -> list[DoctorCheck]:
    async def player() -> list[Check]:
        return [await check_media(config, media)]

    return [player]
