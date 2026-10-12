"""Detecting new items (spec §5.5, `new_item` rules)."""

from typing import Any

from zerknij.core.db import Database

KEEP_PER_TOPIC = 1000
BULK_THRESHOLD = 5


class SeenStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def diff(self, topic: str, current_ids: list[str]) -> list[str]:
        """Returns the IDs from `current_ids` that have not been seen yet, and remembers them.

        The first call for a topic (an empty set from the start) only seeds it and returns []. New
        IDs are returned in the order of `current_ids`. It does not catch SQLite errors: after
        catching an error, do not treat the IDs as new.
        """
        unique = list(dict.fromkeys(current_ids))
        if not self._db.is_seeded(topic):
            self._db.add_seen(topic, unique)
            self._db.mark_seeded(topic)
            return []
        seen = self._db.seen_ids(topic)
        new = [item_id for item_id in unique if item_id not in seen]
        if new:
            # Refreshes seq of all current IDs, so trimming never removes them.
            self._db.add_seen(topic, unique)
            self._db.prune_seen(topic, max(KEEP_PER_TOPIC, len(unique)))
        return new


def new_item_payloads(topic: str, items: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Data of `new_item` events for new items `(id, title)`.

    Above BULK_THRESHOLD items at once it returns a single aggregate event `{topic, count}`.
    """
    if len(items) > BULK_THRESHOLD:
        return [{"topic": topic, "count": len(items)}]
    return [{"topic": topic, "id": item_id, "title": title} for item_id, title in items]
