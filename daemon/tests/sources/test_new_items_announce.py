"""Parametr `announce` w `announce_new_items` (M5, zadanie 2)."""

from deskstation.sources.new_items import announce_new_items
from tests.sources.test_new_items import delivered, fixture


async def test_announce_filters_events_but_remembers_ids() -> None:
    seen, events, subscription = fixture()
    announce_new_items(seen, events, "mail", [("a", "A")])  # zasiew
    announce_new_items(
        seen,
        events,
        "mail",
        [("a", "A"), ("b", "B"), ("c", "C"), ("d", "D")],
        announce=lambda item_id: item_id != "c",
    )
    assert await delivered(events, subscription) == [
        {"topic": "mail", "id": "b", "title": "B"},
        {"topic": "mail", "id": "d", "title": "D"},
    ]
    # `c` zapamiętane mimo braku zdarzenia: następne wywołanie nie ogłasza go ponownie.
    announce_new_items(seen, events, "mail", [("b", "B"), ("c", "C"), ("d", "D")])
    assert await delivered(events, subscription) == []


async def test_filtered_set_stays_below_bulk_threshold() -> None:
    seen, events, subscription = fixture()
    announce_new_items(seen, events, "mail", [("seed", "S")])  # zasiew
    items = [(f"n{i}", f"T{i}") for i in range(6)]
    announce_new_items(
        seen, events, "mail", [("seed", "S"), *items], announce=lambda item_id: item_id != "n0"
    )
    received = await delivered(events, subscription)
    assert len(received) == 5
    assert all("id" in event for event in received)  # pojedyncze, nie zbiorcze


async def test_without_announce_matches_baseline() -> None:
    seen, events, subscription = fixture()
    announce_new_items(seen, events, "mail", [("1", "A")])
    announce_new_items(seen, events, "mail", [("1", "A"), ("2", "B")])
    assert await delivered(events, subscription) == [{"topic": "mail", "id": "2", "title": "B"}]
