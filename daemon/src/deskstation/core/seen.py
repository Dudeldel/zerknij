"""Wykrywanie nowych elementów (spec §5.5, reguły `new_item`)."""

from typing import Any

from deskstation.core.db import Database

KEEP_PER_TOPIC = 1000
BULK_THRESHOLD = 5


class SeenStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def diff(self, topic: str, current_ids: list[str]) -> list[str]:
        """Zwraca ID z `current_ids`, których jeszcze nie widziano, i zapamiętuje je.

        Pierwsze wywołanie dla tematu (pusty zbiór od zawsze) tylko go zasiewa i zwraca [].
        Nowe ID są zwracane w kolejności `current_ids`. Błędów SQLite nie przechwytuje:
        po przechwyceniu błędu nie traktuj ID jako nowych.
        """
        unique = list(dict.fromkeys(current_ids))
        if not self._db.is_seeded(topic):
            self._db.add_seen(topic, unique)
            self._db.mark_seeded(topic)
            return []
        seen = self._db.seen_ids(topic)
        new = [item_id for item_id in unique if item_id not in seen]
        if new:
            # Odświeża seq wszystkich bieżących ID, więc przycinanie nigdy ich nie usunie.
            self._db.add_seen(topic, unique)
            self._db.prune_seen(topic, max(KEEP_PER_TOPIC, len(unique)))
        return new


def new_item_payloads(topic: str, items: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Dane zdarzeń `new_item` dla nowych elementów `(id, tytuł)`.

    Powyżej BULK_THRESHOLD elementów naraz zwraca jedno zdarzenie zbiorcze `{topic, count}`.
    """
    if len(items) > BULK_THRESHOLD:
        return [{"topic": topic, "count": len(items)}]
    return [{"topic": topic, "id": item_id, "title": title} for item_id, title in items]
