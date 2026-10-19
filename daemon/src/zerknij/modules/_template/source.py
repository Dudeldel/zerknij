"""The `example` topic: change its data model, the parsing of the response and the lock counter.

The model is part of the protocol: after changing it, regenerate `protocol/schema.json` and
update the samples and the display.
"""

from typing import Any

import structlog
from pydantic import BaseModel, ValidationError

from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus
from zerknij.core.new_items import announce_new_items
from zerknij.core.preview import preview
from zerknij.core.seen import SeenStore
from zerknij.core.supervisor import PollingSource
from zerknij.core.topics import ErrorKind
from zerknij.modules._template.client import SERVICE, ExampleClient
from zerknij.modules._template.config import ExampleConfig

log = structlog.get_logger(__name__)

TOPIC = "example"


class ExampleItem(BaseModel):
    id: str
    title: str
    url: str


class ExampleData(BaseModel):
    count: int  # every item, also those beyond `api.max_items`
    items: list[ExampleItem]


def example_count(data: dict[str, Any]) -> int:
    """What a locked screen shows of the topic (`lock="counter"`): the number of items."""
    # Unvalidated on purpose: `PrivacyGate` rejects a value that is not a count (fail-closed).
    count: int = data["count"]
    return count


def parse_items(raw: dict[str, Any]) -> list[ExampleItem]:
    try:
        items = [ExampleItem.model_validate(entry) for entry in raw["items"]]
    except (KeyError, TypeError, ValidationError) as exc:
        # Only the class: the exception text may carry response content.
        log.warning("example_parse_error", error=type(exc).__name__)
        raise SourceFailure(
            ErrorKind.INTERNAL,
            f"{SERVICE}: nieoczekiwany kształt odpowiedzi ({type(exc).__name__})",
        ) from exc
    return [item.model_copy(update={"title": preview(item.title)}) for item in items]


class ExampleSource(PollingSource):
    topic = TOPIC

    def __init__(
        self,
        client: ExampleClient,
        config: ExampleConfig,
        *,
        max_items: int,
        seen: SeenStore,
        events: EventBus,
    ) -> None:
        self._client = client
        self._config = config
        self._max_items = max_items
        self._seen = seen
        self._events = events

    async def poll(self) -> ExampleData:
        items = parse_items(await self._client.fetch_status())
        data = ExampleData(count=len(items), items=items[: self._max_items])
        # Last, with no `await` before the return: the Supervisor publishes the topic in the same
        # loop step, so the event does not overtake the data. All items, not only the trimmed ones.
        announce_new_items(
            self._seen, self._events, TOPIC, [(item.id, item.title) for item in items]
        )
        return data

    def interval(self) -> float:
        return self._config.interval_s
