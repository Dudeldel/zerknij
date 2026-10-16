"""Chrome extension hub (spec §4.1, §8.1): report of watched tabs and `open_or_focus`.

Tab content (titles, addresses) is carried by the `tabs` frame; it does not reach logs, topics,
`health` or error messages (spec §12). The log has only numbers, booleans and constants. Meet and
`tab_group` are added by task 7, `open_tabs` by the `browser.tabs` macro step.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from zerknij.contracts.browser import TAB_GROUP_COLORS, BrowserTabs, MeetJoin, UrlOpener
from zerknij.core.clock import Clock
from zerknij.core.events import EventBus
from zerknij.core.timers import CallLater, TimerHandle, loop_call_later
from zerknij.core.urls import INVALID_URL_MESSAGE, is_web_url
from zerknij.hubs.base import (
    ExtensionError,
    ExtensionHub,
    ExtensionUnavailable,
    to_action_error,
)
from zerknij.modules.browser.config import BrowserConfig
from zerknij.modules.browser.watch import default_match, watched_apps
from zerknij.platform.launcher import LaunchError

log = structlog.get_logger(__name__)

NAME = "chrome"
LABEL = "Chrome"
OPEN_TIMEOUT_S = 5.0
MAX_TABS = 500
MAX_URL_CHARS = 8192
MAX_TITLE_CHARS = 1024

# Meet and tab_group (task 7); open_tabs has the same budget as tab_group.
MEET_JOIN_TIMEOUT_S = 5.0
AUTOJOIN_RESULT_TIMEOUT_S = 60.0
MEET_REASONS = frozenset({"no_prejoin", "no_join_button", "toggle_failed"})
NO_RESULT = "no_result"
TAB_GROUP_CONNECT_S = 20.0
TAB_GROUP_TIMEOUT_S = 8.0
OPEN_TABS_MAX = 20
OPEN_TABS_TITLE_MAX = 200


class ExtTab(BaseModel):
    """One watched tab from the `tabs` frame (snake_case keys as in the extension)."""

    model_config = ConfigDict(strict=True, extra="ignore", frozen=True)

    id: int
    window_id: int
    url: str = Field(max_length=MAX_URL_CHARS)
    title: str = Field(max_length=MAX_TITLE_CHARS)
    active: bool
    group_id: int


class ExtTabs(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    tabs: list[ExtTab] = Field(max_length=MAX_TABS)


class ExtMeetResult(BaseModel):
    """Auto-join result from the Meet content script (the `event` event)."""

    model_config = ConfigDict(strict=True, extra="ignore")

    path: str = Field(min_length=1, max_length=200)
    reason: str = Field(default="", max_length=40)


@dataclass
class _AutojoinWait:
    """Waiting for the auto-join result under the Meet path key."""

    event_id: str
    timer: TimerHandle


class BrowserHub(ExtensionHub):
    """Chrome hub: keeps the last report of watched tabs and sends open commands."""

    def __init__(
        self,
        *,
        clock: Clock,
        browser: BrowserConfig,
        events: EventBus,
        launch_browser: Callable[[str], Awaitable[None]] | None = None,
        call_later: CallLater | None = None,
    ) -> None:
        super().__init__(name=NAME, label=LABEL, clock=clock)
        self._browser = browser
        self._events = events
        self._launch_browser = launch_browser
        self._call_later = call_later if call_later is not None else loop_call_later
        self._tabs: tuple[ExtTab, ...] | None = None
        self._autojoin: dict[str, _AutojoinWait] = {}

    @property
    def tabs(self) -> tuple[ExtTab, ...] | None:
        return self._tabs

    def config_payload(self) -> dict[str, Any]:
        return {"watch": self._browser.watch.model_dump(), "meet": self._browser.meet.model_dump()}

    def on_connected(self) -> None:
        self._tabs = None

    def on_disconnected(self) -> None:
        self._tabs = None

    def on_message(self, type: str, payload: dict[str, Any]) -> None:
        if type != "tabs":
            super().on_message(type, payload)
            return
        try:
            frame = ExtTabs.model_validate(payload)
        except ValidationError as exc:
            errors = exc.errors()
            log.warning(
                "chrome_tabs_invalid",
                ext=self.name,
                errors=len(errors),
                error_type=errors[0]["type"] if errors else "unknown",
            )
            return
        watch = self._browser.watch.model_dump()
        kept = tuple(tab for tab in frame.tabs if watched_apps(tab.url, watch))
        dropped = len(frame.tabs) - len(kept)
        if dropped:
            log.info("chrome_tabs_dropped", ext=self.name, count=dropped)
        self._tabs = kept
        self.notify()

    async def open_or_focus(self, url: str, match: str) -> bool:
        """Switches to an existing tab or opens a new one; `True` = a new tab."""
        result = await self.request(
            "open_or_focus", {"url": url, "match": match}, timeout_s=OPEN_TIMEOUT_S
        )
        created = result.get("created") is True
        log.info("chrome_open_or_focus", ext=self.name, created=created)
        return created

    async def meet_join(self, url: str, *, event_id: str) -> bool:
        """Sends `meet_join`; with auto-join it arms the wait for the result."""
        result = await self.request("meet_join", {"url": url}, timeout_s=MEET_JOIN_TIMEOUT_S)
        autojoin = result.get("autojoin") is True
        log.info("chrome_meet_join", ext=self.name, autojoin=autojoin)
        if autojoin:
            self._arm_autojoin(urlsplit(url).path.lower(), event_id)
        return autojoin

    def _arm_autojoin(self, key: str, event_id: str) -> None:
        previous = self._autojoin.pop(key, None)
        if previous is not None:
            previous.timer.cancel()
        timer = self._call_later(AUTOJOIN_RESULT_TIMEOUT_S, lambda: self._on_no_result(key))
        self._autojoin[key] = _AutojoinWait(event_id=event_id, timer=timer)

    def _on_no_result(self, key: str) -> None:
        wait = self._autojoin.pop(key, None)
        if wait is None:
            return
        self._events.emit("meet.autojoin_failed", {"event_id": wait.event_id, "reason": NO_RESULT})
        log.info("chrome_meet_no_result", ext=self.name)

    def on_event(self, kind: str, data: dict[str, Any]) -> None:
        if kind not in ("meet_joined", "meet_autojoin_failed"):
            super().on_event(kind, data)
            return
        try:
            result = ExtMeetResult.model_validate(data)
        except ValidationError:
            log.warning("chrome_meet_result_invalid", ext=self.name)
            return
        wait = self._autojoin.pop(result.path.lower(), None)
        reason = result.reason if result.reason in MEET_REASONS else "unknown"
        if wait is not None:
            wait.timer.cancel()
            if kind == "meet_autojoin_failed":
                self._events.emit(
                    "meet.autojoin_failed", {"event_id": wait.event_id, "reason": reason}
                )
        log.info(
            "chrome_meet_result", ext=self.name, kind=kind, reason=reason, matched=wait is not None
        )

    async def tab_group(self, title: str, color: str, urls: Sequence[str]) -> dict[str, Any]:
        """Tab group (§9, M7): without the extension it starts Chrome and waits for the
        connection.
        """
        if not 1 <= len(title) <= 64 or not title.isprintable():
            raise ValueError("tab_group: tytuł grupy musi mieć 1–64 znaki")
        if color not in TAB_GROUP_COLORS:
            raise ValueError(f"tab_group: nieznany kolor {color!r}")
        url_list = list(urls)
        if not 1 <= len(url_list) <= 20 or not all(is_web_url(u) for u in url_list):
            raise ValueError("tab_group: oczekiwano 1–20 adresów http(s)")
        await self._ensure_connected(url_list[0])
        result = await self.request(
            "tab_group",
            {"title": title, "color": color, "urls": url_list},
            timeout_s=TAB_GROUP_TIMEOUT_S,
        )
        created = _created_count(result)
        log.info("chrome_tab_group", ext=self.name, created=created)
        return {"created": created}

    async def open_tabs(self, tabs: Sequence[Mapping[str, str | None]]) -> dict[str, Any]:
        """Tabs without a group (the `browser.tabs` step): existing ones stay open, missing ones are
        added.

        Without the extension it starts Chrome with the first address and waits for the connection;
        the extension then finds that tab open and does not duplicate it.
        """
        params = _open_tabs_params(tabs)
        await self._ensure_connected(params[0]["url"])
        result = await self.request("open_tabs", {"tabs": params}, timeout_s=TAB_GROUP_TIMEOUT_S)
        created = _created_count(result)
        log.info("chrome_open_tabs", ext=self.name, tabs=len(params), created=created)
        return {"created": created}

    async def _ensure_connected(self, url: str) -> None:
        """Without a connected extension it starts Chrome with `url` and waits for the
        connection.
        """
        if self.connected:
            return
        if self._launch_browser is None:
            raise ExtensionUnavailable("Chrome: rozszerzenie niepołączone")
        await self._launch_browser(url)
        log.info("chrome_browser_launch", ext=self.name)
        if not await self.wait_connected(TAB_GROUP_CONNECT_S):
            raise ExtensionUnavailable(
                f"Chrome: rozszerzenie nie połączyło się w {TAB_GROUP_CONNECT_S:g} s"
            )

    async def close(self) -> None:
        for wait in self._autojoin.values():
            wait.timer.cancel()
        self._autojoin.clear()
        await super().close()


def _created_count(result: Mapping[str, Any]) -> int:
    """Number of new tabs from the command result; anything other than a non-negative number is
    0.
    """
    raw = result.get("created")
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else 0


def _open_tabs_params(tabs: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """`open_tabs` parameters: 1–20 tabs `{url}` or `{url, title}` (`title: None` is omitted)."""
    items = list(tabs)
    if not 1 <= len(items) <= OPEN_TABS_MAX:
        raise ValueError(f"open_tabs: oczekiwano 1–{OPEN_TABS_MAX} kart")
    params: list[dict[str, str]] = []
    for item in items:
        url = item.get("url") if isinstance(item, Mapping) else None
        if not isinstance(url, str) or not is_web_url(url):
            raise ValueError("open_tabs: oczekiwano adresu http(s)")
        title = item.get("title")
        if title is None:
            params.append({"url": url})
            continue
        if (
            not isinstance(title, str)
            or not 1 <= len(title) <= OPEN_TABS_TITLE_MAX
            or not title.isprintable()
        ):
            raise ValueError(
                f"open_tabs: tytuł karty musi mieć 1–{OPEN_TABS_TITLE_MAX} drukowalnych znaków"
            )
        params.append({"url": url, "title": title})
    return params


class ExtensionUrlOpener:
    """`UrlOpener` for open actions: the extension when connected; otherwise `fallback`."""

    def __init__(self, hub: BrowserHub, fallback: UrlOpener) -> None:
        self._hub = hub
        self._fallback = fallback

    async def open(self, url: str, *, match: str | None = None) -> None:
        if not is_web_url(url):
            raise LaunchError(INVALID_URL_MESSAGE)
        if match is not None and not is_web_url(match):
            raise ValueError("match musi być adresem http(s)")
        if not self._hub.connected:
            await self._fallback.open(url, match=match)
            return
        try:
            await self._hub.open_or_focus(url, match if match is not None else default_match(url))
        except ExtensionError as exc:
            raise to_action_error(exc) from exc


if TYPE_CHECKING:
    # Enforced by `mypy src`: the hub and the opener must satisfy the shared contracts.
    def _conforms(hub: BrowserHub, opener: ExtensionUrlOpener) -> None:
        _tabs: BrowserTabs = hub
        _meet: MeetJoin = hub
        _opener: UrlOpener = opener
