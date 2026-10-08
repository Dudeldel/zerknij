"""Otwieranie adresów w Chrome (spec §9, §12)."""

import re
from collections.abc import Sequence
from typing import Protocol
from urllib.parse import urlsplit

from deskstation.integrations.launcher import Launcher, LaunchError

_WEB_SCHEME = re.compile(r"https?://", re.IGNORECASE)

# Treść adresu nie trafia do komunikatu błędu (spec §12); stała dzielona przez openery M4.
INVALID_URL_MESSAGE = "Można otworzyć tylko adres http lub https z nazwą hosta"


class UrlOpener(Protocol):
    """Otwiera adres w przeglądarce (ChromeOpener: komenda; M4 doda wariant z rozszerzeniem).

    `match` to początek adresu karty, której szuka rozszerzenie (M4); `None` oznacza regułę
    domyślną z §8.1 (pochodzenie + ścieżka). Opener bez rozszerzenia ignoruje `match`.
    """

    async def open(self, url: str, *, match: str | None = None) -> None: ...


def is_web_url(url: str) -> bool:
    """http(s) z niepustym hostem, bez znaków sterujących i bez niczego przed schematem."""
    if not url.isprintable() or _WEB_SCHEME.match(url) is None:
        return False
    try:
        return bool(urlsplit(url).hostname)
    except ValueError:  # np. niedomknięty nawias adresu IPv6
        return False


class ChromeOpener:
    def __init__(self, launcher: Launcher, chrome_command: Sequence[str]) -> None:
        self._launcher = launcher
        self._chrome_command = list(chrome_command)

    async def open(self, url: str, *, match: str | None = None) -> None:
        # `match` dotyczy tylko wariantu z rozszerzeniem; tu zawsze nowa karta.
        # Spec §12: flagi Chrome (np. --renderer-cmd-prefix) pozwalają uruchomić dowolną
        # komendę, więc w argv ląduje wyłącznie adres http(s). Treści adresu nie ma w błędzie.
        if not is_web_url(url):
            raise LaunchError(INVALID_URL_MESSAGE)
        await self._launcher.launch([*self._chrome_command, url])
