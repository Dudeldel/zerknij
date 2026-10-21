"""Opening URLs in Chrome by its command: the fallback without the extension (spec §9, §12)."""

from collections.abc import Sequence

from zerknij.core.urls import INVALID_URL_MESSAGE, is_web_url
from zerknij.platform.launcher import AppLauncher, LaunchError

NO_BROWSER_MESSAGE = "Nie znaleziono Chrome ani Edge (browser.chrome_command w config.yaml)"


class ChromeOpener:
    """Opens URLs with `chrome_command`, or with the platform's browser when that is `None`."""

    def __init__(self, launcher: AppLauncher, chrome_command: Sequence[str] | None) -> None:
        self._launcher = launcher
        self._chrome_command = None if chrome_command is None else list(chrome_command)

    async def open(self, url: str, *, match: str | None = None) -> None:
        # `match` applies only to the extension variant; here it is always a new tab.
        # Spec §12: Chrome flags (e.g. --renderer-cmd-prefix) allow running an arbitrary command,
        # so only the http(s) URL ends up in argv. The URL content is not in the error.
        if not is_web_url(url):
            raise LaunchError(INVALID_URL_MESSAGE)
        command = self._chrome_command or self._launcher.browser_command()
        if command is None:
            raise LaunchError(NO_BROWSER_MESSAGE)
        await self._launcher.launch([*command, url])
