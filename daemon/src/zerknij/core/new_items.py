"""Announcing new topic items as `new_item` events (spec §5.5)."""

import sqlite3
from collections.abc import Callable, Sequence

import structlog

from zerknij.core.events import EventBus
from zerknij.core.seen import SeenStore, new_item_payloads

log = structlog.get_logger(__name__)


def announce_new_items(
    seen: SeenStore,
    events: EventBus,
    topic: str,
    items: Sequence[tuple[str, str]],
    *,
    announce: Callable[[str], bool] | None = None,
) -> None:
    """Emits `new_item` for `(id, title)` items that `seen` has not seen yet.

    The source calls this at the very end of `poll()`, right before returning the topic data,
    with no `await` in between: the Supervisor publishes the topic in the same loop step, so the
    event does not overtake the data. `items` is all the topic's items in its order, not only
    those trimmed to `api.max_items`; otherwise an item outside the trimmed list would be
    announced only when it appears on it. The first call for a topic only seeds it.
    A SQLite error does not break the refresh (the topic data reaches the store anyway), but then
    nothing is announced: without certainty about what is new, it is better to skip than to
    announce everything.

    `announce`: a filter of new IDs. IDs for which it returns `False` are remembered by `SeenStore`
    through `diff` (so they will not come back as new) but get no event; the batch threshold is
    counted after the filter. `None` keeps behavior unchanged (M2 and M3 calls stay untouched).
    """
    try:
        new_ids = seen.diff(topic, [item_id for item_id, _ in items])
    except sqlite3.Error as exc:
        # No IDs or titles: that is content, which must not reach the logs.
        log.warning("seen_store_failed", topic=topic, error=type(exc).__name__)
        return
    if announce is not None:
        new_ids = [item_id for item_id in new_ids if announce(item_id)]
    titles: dict[str, str] = {}
    for item_id, title in items:
        titles.setdefault(item_id, title)
    for payload in new_item_payloads(topic, [(item_id, titles[item_id]) for item_id in new_ids]):
        events.emit("new_item", payload)
