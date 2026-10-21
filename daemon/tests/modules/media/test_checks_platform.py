"""`doctor` line of the media module: the failure text comes from the platform's `MediaError`.

Not marked `linux_only` (the fake platform media is neutral), so it runs on both systems;
`test_checks.py` keeps the Linux variants.
"""

from zerknij.core.checks import Check
from zerknij.modules.media.checks import check_media
from zerknij.modules.media.config import MediaConfig
from zerknij.platform.media import MediaError


class FailingMedia:
    def __init__(self, message: str) -> None:
        self._message = message

    async def player_running(self, player: str) -> bool:
        raise MediaError(self._message)


async def test_media_error_message_from_platform() -> None:
    media = FailingMedia("SMTC: brak menedżera sesji")
    check = await check_media(MediaConfig(player="spotify"), media)  # type: ignore[arg-type]
    assert check == Check("media (spotify)", False, "SMTC: brak menedżera sesji")
