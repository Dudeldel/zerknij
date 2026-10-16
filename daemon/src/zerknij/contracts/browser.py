"""Browser services: opening URLs, tab groups, tabs and Meet joins."""

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from zerknij.core.modules import ServiceKey

# Chrome tab group colors (`chrome.tabGroups`); used by `BrowserHub.tab_group` and the macro config.
TAB_GROUP_COLORS: tuple[str, ...] = (
    "grey",
    "blue",
    "red",
    "yellow",
    "green",
    "pink",
    "purple",
    "cyan",
    "orange",
)


class UrlOpener(Protocol):
    """Opens a URL in the browser (through the extension, falling back to the Chrome command).

    `match` is the beginning of the URL of the tab the extension looks for (M4); `None` means the
    default rule from §8.1 (origin + path). An opener without the extension ignores `match`.
    """

    async def open(self, url: str, *, match: str | None = None) -> None: ...


class BrowserTabs(Protocol):
    """What the `browser.tab_group` and `browser.tabs` macro steps call on the browser hub."""

    async def tab_group(self, title: str, color: str, urls: Sequence[str]) -> dict[str, Any]: ...

    async def open_tabs(self, tabs: Sequence[Mapping[str, str | None]]) -> dict[str, Any]: ...


class MeetJoin(Protocol):
    """What the Meet action calls on the browser hub: auto-join only with the extension connected
    (otherwise the action opens the address with the `UrlOpener`).
    """

    @property
    def connected(self) -> bool: ...

    async def meet_join(self, url: str, *, event_id: str) -> bool: ...


URL_OPENER: ServiceKey[UrlOpener] = ServiceKey("UrlOpener")
BROWSER_TABS: ServiceKey[BrowserTabs] = ServiceKey("BrowserTabs")
MEET_JOIN: ServiceKey[MeetJoin] = ServiceKey("MeetJoin")
