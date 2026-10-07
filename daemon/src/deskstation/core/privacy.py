"""Bramka prywatności (spec §6): jedyne wyjście danych do klientów."""

from collections.abc import Callable
from typing import Any

import structlog

from deskstation.core.events import Event
from deskstation.core.topics import TopicState, TopicStatus

log = structlog.get_logger(__name__)

VISIBLE_TOPICS = frozenset({"clock", "session", "weather", "health"})

# Temat -> funkcja licząca N dla `data: {count: N}` poza stanem `active` (spec §6).
# Kolejne etapy dopisują tu swoje tematy. Temat spoza VISIBLE_TOPICS i COUNTERS jest ukrywany
# w całości (fail-closed).
COUNTERS: dict[str, Callable[[dict[str, Any]], int]] = {
    # Liczba wszystkich ticketów (suma `counts`), nie długość przyciętej listy `issues`.
    "jira": lambda data: sum(data["counts"].values()),
    # Liczba PR-ów w temacie (po wszystkich repo z configu).
    "bitbucket": lambda data: len(data["reviews"]),
    # M3 (Google): N z `data`, czyli po przycięciu list do `api.max_items`.
    "calendar": lambda data: len(data["events"]),
    "chat": lambda data: data["unread_total"],
    "tasks": lambda data: len(data["tasks"]),
    "claude_sessions": lambda data: len(data["sessions"]),
    # M4: suma nieprzeczytanych z tytułów kart obu komunikatorów.
    "messengers": lambda data: _messengers_count(data),
    # Discord: ostatni licznik z LauncherEntry, bez niego suma `unread` rozmów.
    "discord": lambda data: data["unread"],
    # M5 (Thunderbird): suma nieprzeczytanych w folderach Odebrane kont z configu.
    "mail": lambda data: data["unread_total"],
}


def _messengers_count(data: dict[str, Any]) -> int:
    """Suma `unread` obu komunikatorów; składnik spoza liczb ≥ 0 unieważnia licznik."""
    parts = [data["messenger"]["unread"], data["whatsapp"]["unread"]]
    if not all(_valid_count(part) for part in parts):
        raise ValueError("messengers: niepoprawny unread")
    return sum(parts)


# Pola zdarzeń zachowywane poza stanem `active`; zdarzenie spoza mapy traci wszystkie pola.
EVENT_FIELDS_WHEN_LOCKED: dict[str, frozenset[str]] = {
    "session.changed": frozenset({"state"}),
    "new_item": frozenset({"topic", "count"}),
    "meeting.soon": frozenset({"starts_in_s"}),
    "macro.finished": frozenset({"id", "ok"}),
}


def _valid_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_scalar(value: Any) -> bool:
    """Skalar JSON (str, int, float, bool); None i kontenery odpadają."""
    return isinstance(value, str | int | float)


def is_active(session: TopicState | None) -> bool:
    """Treść wolno wysyłać tylko przy świeżym (`ok`) stanie sesji `active`."""
    return (
        session is not None
        and session.status == TopicStatus.OK
        and session.data is not None
        and session.data.get("state") == "active"
    )


class PrivacyGate:
    def __init__(self, *, show_counts: bool) -> None:
        self._show_counts = show_counts

    def project_topic(self, name: str, state: TopicState, *, active: bool) -> TopicState:
        if active or name in VISIBLE_TOPICS:
            return state
        return TopicState(
            status=TopicStatus.REDACTED, updated_at=state.updated_at, data=self._count(name, state)
        )

    def project_event(self, event: Event, *, active: bool) -> Event:
        """Poza `active` zostawia tylko pola z `EVENT_FIELDS_WHEN_LOCKED` o wartościach skalarnych.

        `kind` i pole `topic` w `new_item` przechodzą bez zmian, więc muszą być stałymi z kodu,
        nie treścią.
        """
        if active:
            return event
        keep = EVENT_FIELDS_WHEN_LOCKED.get(event.kind, frozenset())
        data = {
            key: value for key, value in event.data.items() if key in keep and _is_scalar(value)
        }
        if event.kind == "new_item":
            count = event.data.get("count")
            if not _valid_count(count):
                count = 1
            data["count"] = count
        return event.model_copy(update={"data": data})

    def _count(self, name: str, state: TopicState) -> dict[str, Any] | None:
        counter = COUNTERS.get(name)
        if not self._show_counts or counter is None or state.data is None:
            return None
        try:
            count = counter(state.data)
        except Exception as exc:
            # Fail-closed: wyjątek z bramki zatrzymałby snapshot po blokadzie.
            # Log bez treści wyjątku, bo może nieść dane.
            log.warning("privacy_counter_failed", topic=name, error=type(exc).__name__)
            return None
        if not _valid_count(count):
            log.warning("privacy_counter_invalid", topic=name, returned=type(count).__name__)
            return None
        return {"count": count}
