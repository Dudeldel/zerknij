"""Catalog of every topic and event the daemon can publish, and the lock policy built from it."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel

from zerknij.core.modules import EventSpec, Module, TopicSpec
from zerknij.core.privacy import PrivacyPolicy
from zerknij.core.views import view_specs
from zerknij.core_topics import CORE_EVENTS, CORE_TOPICS
from zerknij.modules import BUILTIN_MODULES


@dataclass(frozen=True)
class TopicCatalog:
    topics: Mapping[str, TopicSpec]
    events: Mapping[str, EventSpec]

    @classmethod
    def build(cls, *groups: Iterable[TopicSpec | EventSpec]) -> "TopicCatalog":
        """Merges the groups; a topic name or event kind declared twice is a `ValueError`.

        Each topic with views is followed by its derived view topics (`view_specs`), which take
        part in the same check.
        """
        topics: dict[str, TopicSpec] = {}
        events: dict[str, EventSpec] = {}
        for group in groups:
            for spec in group:
                if isinstance(spec, TopicSpec):
                    for topic in (spec, *view_specs(spec)):
                        if topic.name in topics:
                            raise ValueError(f"topic {topic.name!r} declared twice")
                        topics[topic.name] = topic
                else:
                    if spec.kind in events:
                        raise ValueError(f"event {spec.kind!r} declared twice")
                    events[spec.kind] = spec
        return cls(topics=MappingProxyType(topics), events=MappingProxyType(events))

    def models(self) -> dict[str, type[BaseModel]]:
        return {name: spec.model for name, spec in self.topics.items()}

    def privacy(self) -> PrivacyPolicy:
        """Lock policy from the declarations: a topic is visible or a counter only when it says
        so, everything else is hidden (fail-closed); an event keeps only its `locked_fields`.
        """
        return PrivacyPolicy(
            visible=frozenset(name for name, spec in self.topics.items() if spec.lock == "visible"),
            counters=MappingProxyType(
                {
                    name: spec.count
                    for name, spec in self.topics.items()
                    if spec.lock == "counter" and spec.count is not None
                }
            ),
            event_fields=MappingProxyType(
                {
                    kind: spec.locked_fields
                    for kind, spec in self.events.items()
                    if spec.locked_fields
                }
            ),
        )


def full_catalog(modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES) -> TopicCatalog:
    """Core declarations plus every module's topics and events (enabled or not)."""
    return TopicCatalog.build(
        CORE_TOPICS,
        CORE_EVENTS,
        *(group for module in modules for group in (module.topics, module.events)),
    )
