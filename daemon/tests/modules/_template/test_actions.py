"""`example.open` action of the module template: the URL comes only from the topic."""

import pytest

from tests.helpers.clock import FakeClock
from tests.helpers.opener import RecordingOpener
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.db import Database
from zerknij.core.store import StateStore
from zerknij.modules._template.actions import NOT_FOUND, register_example_actions
from zerknij.modules._template.source import ExampleData, ExampleItem
from zerknij.platform.launcher import LaunchError

ITEM = ExampleItem(id="item-1", title="Element 1", url="https://example.com/items/1")


def make_env(*, publish: bool = True) -> tuple[ActionRegistry, RecordingOpener]:
    store = StateStore(Database(None), FakeClock())
    store.register("example")
    if publish:
        store.publish("example", ExampleData(count=1, items=[ITEM]))
    registry = ActionRegistry()
    opener = RecordingOpener()
    register_example_actions(registry, store=store, opener=opener)
    return registry, opener


async def test_opens_the_item_url() -> None:
    registry, opener = make_env()
    assert await registry.invoke("example.open", {"id": "item-1"}, active=True) == {}
    assert opener.urls == [ITEM.url]


@pytest.mark.parametrize("publish", [True, False], ids=["unknown-id", "no-topic-data"])
async def test_unknown_id_is_not_found(publish: bool) -> None:
    registry, opener = make_env(publish=publish)
    with pytest.raises(ActionError) as info:
        await registry.invoke("example.open", {"id": "item-9"}, active=True)
    assert info.value.code == "not_found"
    assert info.value.message == NOT_FOUND
    assert opener.urls == []


async def test_launch_error_is_failed() -> None:
    registry, opener = make_env()
    opener.error = LaunchError("Nie udało się uruchomić przeglądarki")
    with pytest.raises(ActionError) as info:
        await registry.invoke("example.open", {"id": "item-1"}, active=True)
    assert info.value.code == "failed"
    assert info.value.message == "example.open: Nie udało się uruchomić przeglądarki"
