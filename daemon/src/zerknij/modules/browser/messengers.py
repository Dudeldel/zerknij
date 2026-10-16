"""`messengers` topic (spec §7.10): counters from Messenger and WhatsApp tab titles, and the
`messengers.open` action (spec §9).

Tabs come from `BrowserHub` (only those matching `browser.watch`). A tab title is used solely
to read the number: it does not reach the topic, events, logs or error messages (spec §12).
`new_item` has a constant messenger label (decision 3).
"""

import asyncio
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict

from zerknij.contracts.browser import UrlOpener
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.privacy import valid_count
from zerknij.core.supervisor import EventSource, SourceContext
from zerknij.core.topics import ErrorKind
from zerknij.modules.browser.config import BrowserConfig, BrowserWatch, MessengerApp
from zerknij.modules.browser.hub import BrowserHub, ExtTab
from zerknij.modules.browser.watch import watched_apps
from zerknij.platform.launcher import LaunchError

TOPIC = "messengers"
APPS: tuple[MessengerApp, ...] = ("messenger", "whatsapp")
APP_LABELS: dict[MessengerApp, str] = {"messenger": "Messenger", "whatsapp": "WhatsApp"}
SETTLE_S = 30.0
DISPLAY_SETTLE_S = 5.0
NOT_CONNECTED = "Chrome niepołączony"

_DIGITS = re.compile(r"[0-9]{1,5}")


# Messenger at facebook.com/messages (decision 19); the address is also `match` for `open_or_focus`.
MESSENGER_URLS: dict[MessengerApp, str] = {
    "messenger": "https://www.facebook.com/messages/",
    "whatsapp": "https://web.whatsapp.com/",
}


class AppState(BaseModel):
    unread: int
    open: bool


class MessengersData(BaseModel):
    messenger: AppState
    whatsapp: AppState


def _messengers_count(data: dict[str, Any]) -> int:
    """Sum of `unread` of both messengers; a component that is not a number ≥ 0 invalidates the
    counter.
    """
    parts = [data["messenger"]["unread"], data["whatsapp"]["unread"]]
    if not all(valid_count(part) for part in parts):
        raise ValueError("messengers: niepoprawny unread")
    return sum(parts)


def unread_from_title(title: str, pattern: re.Pattern[str]) -> int | None:
    """Number from group 1 of the pattern (1-5 ASCII digits); `None` when there is none."""
    match = pattern.search(title)
    if match is None or match.re.groups < 1:
        return None
    group = match.group(1)
    if group is None or _DIGITS.fullmatch(group) is None:
        return None
    return int(group)


def build_messengers(
    tabs: Sequence[ExtTab], watch: BrowserWatch, pattern: re.Pattern[str]
) -> MessengersData:
    """Maximum of the numbers from titles of matching tabs per messenger; `open` when a tab
    exists."""
    watch_dump = watch.model_dump()
    unread: dict[MessengerApp, int] = dict.fromkeys(APPS, 0)
    opened: dict[MessengerApp, bool] = dict.fromkeys(APPS, False)
    for tab in tabs:
        apps = watched_apps(tab.url, watch_dump)
        if not apps:
            continue
        number = unread_from_title(tab.title, pattern)
        for app in APPS:
            if app not in apps:
                continue
            opened[app] = True
            if number is not None and number > unread[app]:
                unread[app] = number
    return MessengersData(
        messenger=AppState(unread=unread["messenger"], open=opened["messenger"]),
        whatsapp=AppState(unread=unread["whatsapp"], open=opened["whatsapp"]),
    )


def initial_reference(data: Mapping[str, Any] | None, app: MessengerApp) -> int | None:
    """Last published counter of an open tab (after a restart from SQLite); otherwise `None`."""
    if not isinstance(data, Mapping):
        return None
    state = data.get(app)
    if not isinstance(state, Mapping) or state.get("open") is not True:
        return None
    unread = state.get("unread")
    if isinstance(unread, int) and not isinstance(unread, bool) and unread >= 0:
        return unread
    return None


class UnreadTracker:
    """`new_item` rule for one messenger (decision 3, pause from decision 23).

    A rise above the baseline is an event immediately; a drop lowers the baseline only after it
    has lasted `settle_s` in total with the tab open (loading and title flicker do not affect
    it). A missing tab and a disconnect pause the drop countdown and do not change the
    baseline. The very first observation only sets it, with a `settle_s` warm-up.
    """

    def __init__(self, initial: int | None, *, settle_s: float = SETTLE_S) -> None:
        self._reference = initial
        self._settle_s = settle_s
        self._warmup_until: float | None = None
        self._dropping = False
        self._drop_elapsed = 0.0  # drop time with the tab open before the last pause
        self._drop_resumed: float | None = None  # `None`: the drop is paused or there is none
        self._last: int | None = None
        self._last_seen: float | None = None

    @property
    def reference(self) -> int | None:
        return self._reference

    def pause(self, now: float | None = None) -> None:
        """Pauses the drop countdown; without `now` it counts up to the last observation."""
        until = now if now is not None else self._last_seen
        if self._drop_resumed is not None and until is not None:
            self._drop_elapsed += max(0.0, until - self._drop_resumed)
        self._drop_resumed = None

    def _end_drop(self) -> None:
        self._dropping = False
        self._drop_elapsed = 0.0
        self._drop_resumed = None

    def observe(self, unread: int, *, open: bool, now: float) -> bool:
        if not open:
            self.pause(now)
            return False
        self._last_seen = now
        if self._reference is None:
            self._reference = unread
            self._warmup_until = now + self._settle_s
            self._last = unread
            return False
        if self._warmup_until is not None:
            if now < self._warmup_until:
                # Maximum from the warm-up (decision 24): a flickering title does not lower the
                # baseline.
                self._reference = max(self._reference, unread)
                self._last = unread
                return False
            self._warmup_until = None
        if self._dropping:
            if self._drop_resumed is None:
                self._drop_resumed = now  # resumption after the tab closes or a disconnect
            elapsed = self._drop_elapsed + (now - self._drop_resumed)
            if self._last is not None and elapsed >= self._settle_s:
                self._reference = self._last
                self._end_drop()
        event = False
        if unread > self._reference:
            event = True
            self._reference = unread
            self._end_drop()
        elif unread == self._reference:
            self._end_drop()
        elif not self._dropping:
            self._dropping = True
            self._drop_elapsed = 0.0
            self._drop_resumed = now
        self._last = unread
        return event


class DisplayUnread:
    """Published `unread` of one messenger (decision 22): a rise immediately, a drop after
    `settle_s` without a number equal to or higher than the displayed one. A closed tab gives 0
    immediately.
    """

    def __init__(self, initial: int | None, *, settle_s: float = DISPLAY_SETTLE_S) -> None:
        self._shown = initial
        self._settle_s = settle_s
        self._low_since: float | None = None

    @property
    def deadline(self) -> float | None:
        """The moment (monotonic clock) at which an ongoing drop will be displayed."""
        return None if self._low_since is None else self._low_since + self._settle_s

    def pause(self) -> None:
        self._low_since = None

    def update(self, unread: int, *, open: bool, now: float) -> int:
        if not open:
            self._shown = None
            self._low_since = None
            return 0
        if self._shown is None or unread >= self._shown:
            self._shown = unread
            self._low_since = None
        elif self._low_since is None:
            self._low_since = now
        elif now - self._low_since >= self._settle_s:
            self._shown = unread
            self._low_since = None
        return self._shown


class MessengersSource(EventSource):
    topic = TOPIC

    def __init__(
        self,
        hub: BrowserHub,
        browser: BrowserConfig,
        *,
        initial: Callable[[], dict[str, Any] | None],
        settle_s: float | None = None,
        display_settle_s: float | None = None,
    ) -> None:
        self._hub = hub
        self._browser = browser
        self._initial = initial
        self._settle_s = settle_s
        self._display_settle_s = display_settle_s

    async def run(self, ctx: SourceContext) -> None:
        settle_s = SETTLE_S if self._settle_s is None else self._settle_s
        display_s = DISPLAY_SETTLE_S if self._display_settle_s is None else self._display_settle_s
        data = self._initial()
        trackers = {
            app: UnreadTracker(initial_reference(data, app), settle_s=settle_s) for app in APPS
        }
        displays = {
            app: DisplayUnread(initial_reference(data, app), settle_s=display_s) for app in APPS
        }
        published: MessengersData | None = None
        subscription = self._hub.subscribe()
        try:
            while True:
                deadlines = [d.deadline for d in displays.values() if d.deadline is not None]
                timeout = max(0.0, min(deadlines) - ctx.clock.monotonic()) if deadlines else None
                woken = True
                try:
                    async with asyncio.timeout(timeout):
                        await subscription.wait()
                except TimeoutError:
                    woken = False  # drop deadline: only the displayed number, without `observe`
                now = ctx.clock.monotonic()
                if not self._hub.connected:
                    for app in APPS:
                        trackers[app].pause(now)
                        displays[app].pause()
                    ctx.fail(ErrorKind.UNAVAILABLE, NOT_CONNECTED)
                    published = None
                    continue
                tabs = self._hub.tabs
                if tabs is None:
                    # A connection without a `tabs` frame (the hub zeroes tabs on connect and
                    # disconnect): the disconnect may have merged with this notification, so a pause
                    # too.
                    for app in APPS:
                        trackers[app].pause(now)
                        displays[app].pause()
                    continue
                raw = build_messengers(tabs, self._browser.watch, self._browser.unread_pattern)
                shown = {}
                for app in APPS:
                    state: AppState = getattr(raw, app)
                    shown[app] = AppState(
                        unread=displays[app].update(state.unread, open=state.open, now=now),
                        open=state.open,
                    )
                current = MessengersData(**shown)
                if current != published:
                    ctx.publish(current)
                    published = current
                if not woken:
                    continue
                for app in APPS:
                    state = getattr(raw, app)
                    if trackers[app].observe(state.unread, open=state.open, now=now):
                        ctx.emit("new_item", {"topic": TOPIC, "id": app, "title": APP_LABELS[app]})
        finally:
            subscription.close()


class OpenParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app: MessengerApp


def register_messengers_actions(registry: ActionRegistry, opener: UrlOpener) -> None:
    async def open_app(params: OpenParams) -> dict[str, Any]:
        url = MESSENGER_URLS[params.app]
        try:
            await opener.open(url, match=url)
        except LaunchError as exc:
            raise ActionError("failed", f"messengers.open: {exc}") from exc
        return {}

    registry.register("messengers.open", OpenParams, open_app)
