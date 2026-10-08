"""Reguła `new_item` (decyzja 3) na zanonimizowanym nagraniu kart z K2 (Review Focus 3).

Nagranie `tabs-1.jsonl` (2026-10-05, decyzje 17–19): tylko Messenger na
`www.facebook.com/messages/e2ee/t/…`, jedna rozmowa; karta `web.whatsapp.com` stale otwarta
z tytułem bez liczby. Tytuł karty z nową wiadomością w tle miga co 2 s między
„(1) Messenger | Facebook” a nazwą nadawcy (bez liczby), co reguła traktuje jak krótki spadek.

Notatkę użytkownik wpisywał po wykonaniu kroku, więc odcinek notatki to ramki od poprzedniej
notatki do niej. Ramki po ostatniej notatce należą do odcinka `PO_KONCU`.

Przebieg (punkt odniesienia Messengera po rozgrzewce: 0):
- `wiadomość w tle`: pierwsze „(1)” przy 271,346 s → jedyne zdarzenie;
- `druga wiadomość ta sama osoba`, `tło 6 min`, `wiadomość inna rozmowa`: ta sama rozmowa,
  liczba zostaje 1 (miganie), bez zdarzeń (decyzja 18);
- `przeczytane`: tytuł bez liczby od 327,5 s;
- `wiadomość po przeczytaniu`: „(1)” przy 340,096 s, 12,6 s po przeczytaniu, więc w oknie
  `SETTLE_S` po spadku → bez zdarzenia (znane ograniczenie decyzji 3);
- `zamknięcie i otwarcie`, `wiadomość przy zamkniętej karcie`: karta po otwarciu bez liczby,
  bez zdarzeń (wiadomość nie pokazała się w tytule; plan zakładał jedno zdarzenie przy
  ponownym otwarciu, decyzja 18);
- po `koniec messenger`: „(1)” przy 410,036 s → zdarzenie (decyzja 23): spadek od ponownego
  otwarcia przy 350,4 s trwał 22,9 s do zamknięcia przy 373,3 s, a po otwarciu przy 387,8 s
  odliczanie biegło dalej (razem 45,1 s ≥ `SETTLE_S`), więc punkt odniesienia spadł do 0.
  Przy zerowaniu spadku (pierwotna decyzja 3) byłoby to 22 s i brak zdarzenia.
"""

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from deskstation.config import BrowserWatch
from deskstation.hubs.browser import ExtTab
from deskstation.hubs.watch import watched_apps
from deskstation.sources.messengers import (
    APPS,
    AppState,
    DisplayUnread,
    UnreadTracker,
    build_messengers,
    unread_from_title,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "chrome"
DEFAULT = re.compile(r"\((\d+)\)")
AFTER_END = "PO_KONCU"


@dataclass
class Replay:
    """Wynik odtworzenia: zdarzenia `(app, t_ms, odcinek)` i publikowany `unread` (decyzja 22)
    w chwili notatki kończącej odcinek."""

    events: list[tuple[str, int, str]] = field(default_factory=list)
    shown_at_note: dict[str, dict[str, int]] = field(default_factory=dict)
    # (app, t_ms) -> (liczba w tytule tej ramki, liczba w tytule poprzedniej ramki)
    numbers: dict[tuple[str, int], tuple[int, int]] = field(default_factory=dict)


def load(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def segments(entries: list[dict[str, Any]]) -> list[str]:
    """Odcinek każdego wpisu: najbliższa następna notatka (albo `PO_KONCU`)."""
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
    """Odtwarza nagranie jak `MessengersSource`: pauza przy `connected` (połączenie bez ramki
    `tabs`) i `disconnected`, termin spadku `DisplayUnread` jak licznik czasu źródła."""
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

# Oczekiwane zdarzenia na plik (wypisane po kroku 0 zadania 6).
EXPECTED_EVENTS: dict[str, list[tuple[str, int, str]]] = {
    "tabs-1.jsonl": [
        ("messenger", 271_346, "wiadomość w tle"),
        ("messenger", 410_036, AFTER_END),
    ],
}
# Wzrost liczby w tytule bez zdarzenia: okno `SETTLE_S` po spadku (ograniczenie decyzji 3).
# 410,036 s daje zdarzenie od decyzji 23 (zamknięcia karty wstrzymują odliczanie spadku).
EXPECTED_QUIET_RISES: dict[str, list[tuple[str, int]]] = {
    "tabs-1.jsonl": [("messenger", 340_096)],
}
# Publikowany `unread` Messengera w chwili notatki (decyzja 22). Miganie tytułu trzyma 1;
# `przeczytane` (notatka 8,8 s po przeczytaniu przy 327,5 s): spadek do 0 po 5 s bez nowej
# ramki; `PO_KONCU`: „(1)” przy 410 s.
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
    """Decyzja 22: miganie trzyma 1, przeczytanie daje 0 po 5 s, zamknięta karta od razu 0."""
    shown = replay(FIXTURES / "tabs-1.jsonl").shown_at_note
    assert {note: values["messenger"] for note, values in shown.items()} == EXPECTED_SHOWN
    assert all(values["whatsapp"] == 0 for values in shown.values())


def test_whatsapp_tab_in_recording_never_counts() -> None:
    result = replay(FIXTURES / "tabs-1.jsonl")
    assert all(app == "messenger" for app, _, _ in result.events)
