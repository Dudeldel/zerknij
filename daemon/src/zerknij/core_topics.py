"""Topics and events of the daemon core, outside any module."""

from zerknij.core.modules import EventSpec, TopicSpec
from zerknij.layout.model import LayoutData
from zerknij.sources.clock import ClockData
from zerknij.sources.health import HealthData
from zerknij.sources.session_logic import SessionData

CORE_TOPICS: tuple[TopicSpec, ...] = (
    TopicSpec("clock", ClockData, lock="visible"),
    TopicSpec("session", SessionData, lock="visible"),
    TopicSpec("layout", LayoutData, lock="visible", volatile=True),
    TopicSpec("health", HealthData, lock="visible"),
)

CORE_EVENTS: tuple[EventSpec, ...] = (
    EventSpec("session.changed", frozenset({"state"})),
    # `topic` is a constant from the code and `count` defaults to 1 in the gate.
    EventSpec("new_item", frozenset({"topic", "count"})),
)
