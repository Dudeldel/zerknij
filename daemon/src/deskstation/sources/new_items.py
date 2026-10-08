"""Ogłaszanie nowych elementów tematu jako zdarzeń `new_item` (spec §5.5)."""

import sqlite3
from collections.abc import Callable, Sequence

import structlog

from deskstation.core.events import EventBus
from deskstation.core.seen import SeenStore, new_item_payloads

log = structlog.get_logger(__name__)


def announce_new_items(
    seen: SeenStore,
    events: EventBus,
    topic: str,
    items: Sequence[tuple[str, str]],
    *,
    announce: Callable[[str], bool] | None = None,
) -> None:
    """Emituje `new_item` dla elementów `(id, tytuł)`, których `seen` jeszcze nie widział.

    Źródło woła to na samym końcu `poll()`, tuż przed zwrotem danych tematu, bez żadnego
    `await` po drodze: Supervisor publikuje temat w tym samym kroku pętli, więc zdarzenie
    nie wyprzedza danych. `items` to wszystkie elementy tematu w jego kolejności, nie tylko
    te przycięte do `api.max_items`; inaczej element spoza przyciętej listy zostałby
    ogłoszony dopiero, gdy się na niej pojawi. Pierwsze wywołanie dla tematu tylko go zasiewa.
    Błąd SQLite nie psuje odświeżenia (dane tematu i tak trafią do magazynu), ale wtedy nie
    ogłasza nic: bez pewności, co jest nowe, lepiej pominąć niż ogłosić wszystko.

    `announce`: filtr nowych ID. ID, dla których daje `False`, `SeenStore` zapamiętuje przez
    `diff` (więc nie wrócą jako nowe), ale nie dostają zdarzenia; próg zbiorczy liczony po
    filtrze. `None` to zachowanie bez zmian (wywołania M2 i M3 zostają nietknięte).
    """
    try:
        new_ids = seen.diff(topic, [item_id for item_id, _ in items])
    except sqlite3.Error as exc:
        # Bez ID i tytułów: to treść, która nie może trafić do logów.
        log.warning("seen_store_failed", topic=topic, error=type(exc).__name__)
        return
    if announce is not None:
        new_ids = [item_id for item_id in new_ids if announce(item_id)]
    titles: dict[str, str] = {}
    for item_id, title in items:
        titles.setdefault(item_id, title)
    for payload in new_item_payloads(topic, [(item_id, titles[item_id]) for item_id in new_ids]):
        events.emit("new_item", payload)
