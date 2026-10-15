"""Opening URLs in Chrome (spec §9, §12)."""

from collections.abc import Sequence
from typing import Protocol

from zerknij.core.urls import INVALID_URL_MESSAGE, is_web_url
from zerknij.platform.launcher import AppLauncher, LaunchError


class UrlOpener(Protocol):
    """Opens a URL in the browser (ChromeOpener: a command; M4 will add an extension variant).

    `match` is the beginning of the URL of the tab the extension looks for (M4); `None` means the
    default rule from §8.1 (origin + path). An opener without the extension ignores `match`.
    """

    async def open(self, url: str, *, match: str | None = None) -> None: ...


class ChromeOpener:
    def __init__(self, launcher: AppLauncher, chrome_command: Sequence[str]) -> None:
        self._launcher = launcher
        self._chrome_command = list(chrome_command)

    async def open(self, url: str, *, match: str | None = None) -> None:
        # `match` applies only to the extension variant; here it is always a new tab.
        # Spec §12: Chrome flags (e.g. --renderer-cmd-prefix) allow running an arbitrary command,
        # so only the http(s) URL ends up in argv. The URL content is not in the error.
        if not is_web_url(url):
            raise LaunchError(INVALID_URL_MESSAGE)
        await self._launcher.launch([*self._chrome_command, url])
