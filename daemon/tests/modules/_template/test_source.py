"""`example` topic of the module template: data, `max_items` and `new_item`."""

from dataclasses import dataclass
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from tests.helpers.clock import FakeClock
from zerknij.core.db import Database
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus, EventSubscription
from zerknij.core.seen import SeenStore
from zerknij.core.topics import ErrorKind
from zerknij.modules._template.client import ExampleClient
from zerknij.modules._template.config import ExampleConfig
from zerknij.modules._template.source import ExampleData, ExampleItem, ExampleSource

URL = "https://api.example.com/status"
TOKEN = SecretStr("t" * 24)


def item(n: int, title: str | None = None) -> dict[str, Any]:
    return {
        "id": f"item-{n}",
        "title": f"Element {n}" if title is None else title,
        "url": f"https://example.com/items/{n}",
    }


def status_body(*items: dict[str, Any]) -> dict[str, Any]:
    return {"items": list(items)}


@dataclass
class Rig:
    source: ExampleSource
    events: EventBus
    subscription: EventSubscription


def make_rig(http: httpx.AsyncClient, *, max_items: int = 20) -> Rig:
    events = EventBus(FakeClock())
    source = ExampleSource(
        ExampleClient(http, URL, TOKEN),
        ExampleConfig(url=URL, interval_s=60),
        max_items=max_items,
        seen=SeenStore(Database(None)),
        events=events,
    )
    return Rig(source, events, events.subscribe())


async def new_items(rig: Rig) -> list[dict[str, Any]]:
    rig.events.emit("test.end", {})
    received: list[dict[str, Any]] = []
    while (event := await rig.subscription.next()).kind != "test.end":
        assert event.kind == "new_item"
        received.append(event.data)
    return received


async def test_poll_publishes_example_data(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).mock(
        return_value=httpx.Response(200, json=status_body(item(1, "Pierwszy\n  element")))
    )
    async with httpx.AsyncClient() as http:
        rig = make_rig(http)
        data = await rig.source.poll()
    assert data == ExampleData(
        count=1,
        items=[
            ExampleItem(id="item-1", title="Pierwszy element", url="https://example.com/items/1")
        ],
    )
    assert rig.source.topic == "example"
    assert rig.source.interval() == 60


async def test_max_items_trims_the_list_but_not_the_count(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).mock(
        return_value=httpx.Response(200, json=status_body(item(1), item(2), item(3)))
    )
    async with httpx.AsyncClient() as http:
        data = await make_rig(http, max_items=2).source.poll()
    assert [i.id for i in data.items] == ["item-1", "item-2"]
    assert data.count == 3


async def test_first_poll_seeds_then_a_new_item_is_announced(
    respx_mock: respx.MockRouter,
) -> None:
    route = respx_mock.get(URL).mock(return_value=httpx.Response(200, json=status_body(item(1))))
    async with httpx.AsyncClient() as http:
        rig = make_rig(http, max_items=1)
        await rig.source.poll()
        assert await new_items(rig) == []
        route.mock(return_value=httpx.Response(200, json=status_body(item(1), item(2, "Nowy"))))
        await rig.source.poll()
    # Announced although `max_items` leaves it off the list.
    assert await new_items(rig) == [{"topic": "example", "id": "item-2", "title": "Nowy"}]


async def test_unexpected_shape_is_internal_failure_without_response_text(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(URL).mock(return_value=httpx.Response(200, json={"items": [{"id": "SEKRET"}]}))
    async with httpx.AsyncClient() as http:
        rig = make_rig(http)
        with pytest.raises(SourceFailure) as info:
            await rig.source.poll()
    assert info.value.kind == ErrorKind.INTERNAL
    assert info.value.message == "Example: nieoczekiwany kształt odpowiedzi (ValidationError)"
    assert await new_items(rig) == []
