"""The `new_item` rule (decision 3) on an anonymised recording of tabs from K2 (Review Focus 3).

The recording `tabs-1.jsonl` (2026-10-05, decisions 17–19): only Messenger on
`www.facebook.com/messages/e2ee/t/…`, one conversation; the `web.whatsapp.com` tab permanently
open with a title without a number. The title of a tab with a new background message flashes
every 2 s between "(1) Messenger | Facebook" and the sender name (no number), which the rule
treats as a short drop.

The user typed each note after performing the step, so a note's segment is the frames from the
previous note up to it. Frames after the last note belong to the `PO_KONCU` segment.

Course (Messenger's reference point after warm-up: 0):
- `wiadomość w tle`: the first "(1)" at 271.346 s → the only event;
- `druga wiadomość ta sama osoba`, `tło 6 min`, `wiadomość inna rozmowa`: the same conversation,
  the count stays 1 (flashing), no events (decision 18);
- `przeczytane`: title without a number from 327.5 s;
- `wiadomość po przeczytaniu`: "(1)" at 340.096 s, 12.6 s after reading, so within the
  `SETTLE_S` window after the drop → no event (a known limitation of decision 3);
- `zamknięcie i otwarcie`, `wiadomość przy zamkniętej karcie`: the tab after opening has no number,
  no events (the message did not show in the title; the plan assumed one event on
  reopening, decision 18);
- after `koniec messenger`: "(1)" at 410.036 s → event (decision 23): the drop from the reopening
  at 350.4 s lasted 22.9 s until the closing at 373.3 s, and after the opening at 387.8 s
  the countdown kept running (45.1 s in total ≥ `SETTLE_S`), so the reference point dropped to 0.
  With the drop reset (original decision 3) it would be 22 s and no event.
"""

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from zerknij.modules.browser.config import BrowserWatch
from zerknij.modules.browser.hub import ExtTab
from zerknij.modules.browser.messengers import (
    APPS,
    AppState,
    DisplayUnread,
    UnreadTracker,
    build_messengers,
    unread_from_title,
)
from zerknij.modules.browser.watch import watched_apps

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "chrome"
DEFAULT = re.compile(r"\((\d+)\)")
AFTER_END = "PO_KONCU"


@dataclass
class Replay:
    """Replay result: events `(app, t_ms, segment)` and the published `unread` (decision 22)
    at the moment of the note ending the segment."""

    events: list[tuple[str, int, str]] = field(default_factory=list)
    shown_at_note: dict[str, dict[str, int]] = field(default_factory=dict)
    # (app, t_ms) -> (number in this frame's title, number in the previous frame's title)
    numbers: dict[tuple[str, int], tuple[int, int]] = field(default_factory=dict)


def load(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def segments(entries: list[dict[str, Any]]) -> list[str]:
    """Segment of each entry: the nearest following note (or `PO_KONCU`)."""
    out = [AFTER_END] * len(entries)
    current = AFTER_END
    for index in range(len(entries) - 1, -1, -1):
        entry = entries[index]
        if entry["type"] == "note":
            current = entry["text"]
        out[index] = current
    return out


def title_number(tabs: list[ExtTab], app: str, watch: BrowserWatch) -> int:
    numbers = [
        unread_from_title(tab.title, DEFAULT) or 0
        for tab in tabs
        if app in watched_apps(tab.url, watch.model_dump())
    ]
    return max(numbers, default=0)


def replay(path: Path) -> Replay:
    """Replays the recording like `MessengersSource`: pause on `connected` (a connection without a
    `tabs` frame) and `disconnected`, `DisplayUnread` drop deadline like the source's timer."""
    entries = load(path)
    names = segments(entries)
    watch = BrowserWatch()
    trackers = {app: UnreadTracker(None) for app in APPS}
    displays = {app: DisplayUnread(None) for app in APPS}
    raw: dict[str, AppState] = {app: AppState(unread=0, open=False) for app in APPS}
    shown: dict[str, int] = dict.fromkeys(APPS, 0)
    previous_number: dict[str, int] = defaultdict(int)
    result = Replay()
    for entry, segment in zip(entries, names, strict=True):
        now = entry["t_ms"] / 1000
        for app in APPS:
            deadline = displays[app].deadline
            if deadline is not None and deadline <= now:
                shown[app] = displays[app].update(raw[app].unread, open=raw[app].open, now=deadline)
        if entry["type"] in ("connected", "disconnected"):
            for app in APPS:
                trackers[app].pause(now)
                displays[app].pause()
            continue
        if entry["type"] == "note":
            result.shown_at_note[entry["text"]] = dict(shown)
            continue
        if entry["type"] != "tabs":
            continue
        tabs = [ExtTab.model_validate(tab) for tab in entry["tabs"]]
        data = build_messengers(tabs, watch, DEFAULT)
        for app in APPS:
            state: AppState = getattr(data, app)
            raw[app] = state
            shown[app] = displays[app].update(state.unread, open=state.open, now=now)
            if trackers[app].observe(state.unread, open=state.open, now=now):
                result.events.append((app, entry["t_ms"], segment))
            number = title_number(tabs, app, watch)
            result.numbers[(app, entry["t_ms"])] = (number, previous_number[app])
            previous_number[app] = number
    result.shown_at_note[AFTER_END] = dict(shown)
    return result


RECORDINGS = sorted(FIXTURES.glob("tabs-*.jsonl"))

# Expected events per file (written out after step 0 of task 6).
EXPECTED_EVENTS: dict[str, list[tuple[str, int, str]]] = {
    "tabs-1.jsonl": [
        ("messenger", 271_346, "wiadomość w tle"),
        ("messenger", 410_036, AFTER_END),
    ],
}
# Number increase in the title with no event: `SETTLE_S` window after a drop (decision 3 limit).
# 410.036 s gives an event since decision 23 (tab closings pause the drop countdown).
EXPECTED_QUIET_RISES: dict[str, list[tuple[str, int]]] = {
    "tabs-1.jsonl": [("messenger", 340_096)],
}
# Messenger's published `unread` at the time of the note (decision 22). Title flashing holds 1;
# `przeczytane` (note 8.8 s after reading at 327.5 s): a drop to 0 after 5 s without a new
# frame; `PO_KONCU`: "(1)" at 410 s.
EXPECTED_SHOWN: dict[str, int] = {
    "start messenger": 0,
    "załadowane": 0,
    "przeładowane": 0,
    "wiadomość w tle": 1,
    "druga wiadomość ta sama osoba": 1,
    "tło 6 min": 1,
    "wiadomość inna rozmowa": 1,
    "przeczytane": 0,
    "wiadomość po przeczytaniu": 0,
    "zamknięcie i otwarcie": 0,
    "wiadomość przy zamkniętej karcie": 0,
    "koniec messenger": 0,
    AFTER_END: 1,
}
QUIET_SEGMENTS = (
    "załadowane",
    "przeładowane",
    "przeładowanie",
    "zamknięcie i otwarcie",
)


def test_recordings_present() -> None:
    assert [path.name for path in RECORDINGS] == sorted(EXPECTED_EVENTS)


@pytest.mark.parametrize("path", RECORDINGS, ids=lambda path: path.name)
def test_events_match_expected(path: Path) -> None:
    assert replay(path).events == EXPECTED_EVENTS[path.name]


@pytest.mark.parametrize("path", RECORDINGS, ids=lambda path: path.name)
def test_no_events_while_loading_reloading_or_reopening(path: Path) -> None:
    events = replay(path).events
    assert [event for event in events if event[2] in QUIET_SEGMENTS] == []


@pytest.mark.parametrize("path", RECORDINGS, ids=lambda path: path.name)
def test_known_quiet_rises_are_rises_without_event(path: Path) -> None:
    result = replay(path)
    with_event = {(app, t_ms) for app, t_ms, _ in result.events}
    for rise in EXPECTED_QUIET_RISES[path.name]:
        number, previous = result.numbers[rise]
        assert number > previous == 0
        assert rise not in with_event


@pytest.mark.parametrize("path", RECORDINGS, ids=lambda path: path.name)
def test_events_only_on_frames_with_a_rising_number(path: Path) -> None:
    result = replay(path)
    for app, t_ms, _ in result.events:
        number, previous = result.numbers[(app, t_ms)]
        assert number > previous


def test_published_count_at_segment_end() -> None:
    """Decision 22: flashing holds 1, reading gives 0 after 5 s, a closed tab gives 0 at once."""
    shown = replay(FIXTURES / "tabs-1.jsonl").shown_at_note
    assert {note: values["messenger"] for note, values in shown.items()} == EXPECTED_SHOWN
    assert all(values["whatsapp"] == 0 for values in shown.values())


def test_whatsapp_tab_in_recording_never_counts() -> None:
    result = replay(FIXTURES / "tabs-1.jsonl")
    assert all(app == "messenger" for app, _, _ in result.events)
