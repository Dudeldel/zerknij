from typing import Any

import pytest
from pydantic import BaseModel

from zerknij.api.schema import TOPIC_MODELS
from zerknij.catalog import TopicCatalog, full_catalog
from zerknij.core.model import Strict
from zerknij.core.modules import EventSpec, Module, ModuleParts, TopicSpec
from zerknij.core.privacy import PrivacyGate
from zerknij.core.sections import SectionSpec
from zerknij.core.topics import TopicState, TopicStatus
from zerknij.core_topics import CORE_EVENTS, CORE_TOPICS
from zerknij.sources.clock import ClockData
from zerknij.unmigrated import UNMIGRATED_EVENTS, UNMIGRATED_TOPICS

SECRET = "SEKRET-DEMO-40005"


class SampleConfig(Strict):
    enabled: bool = True


class SampleTopic(BaseModel):
    n: int = 0


def _build(_ctx: Any) -> ModuleParts:
    return ModuleParts()


def sample_module(*topics: TopicSpec, events: tuple[EventSpec, ...] = ()) -> Module[Any, Any]:
    return Module(
        id="sample",
        name="Sample",
        section=SectionSpec("sample", SampleConfig),
        build=_build,
        topics=topics,
        events=events,
    )


def test_duplicate_topic_across_groups_raises() -> None:
    with pytest.raises(ValueError, match="clock"):
        TopicCatalog.build(CORE_TOPICS, (TopicSpec("clock", ClockData, lock="visible"),))


def test_duplicate_event_across_groups_raises() -> None:
    with pytest.raises(ValueError, match="new_item"):
        TopicCatalog.build(CORE_EVENTS, (EventSpec("new_item"),))


def test_module_topic_with_core_name_raises() -> None:
    module = sample_module(TopicSpec("weather", SampleTopic))
    with pytest.raises(ValueError, match="weather"):
        full_catalog((module,))


def test_core_topics_are_visible() -> None:
    assert {spec.name: spec.lock for spec in CORE_TOPICS} == {
        "clock": "visible",
        "session": "visible",
        "health": "visible",
    }
    assert {spec.kind for spec in CORE_EVENTS} == {"session.changed", "new_item"}
    assert {spec.kind for spec in UNMIGRATED_EVENTS} == {"meeting.soon", "macro.finished"}


def test_volatile_topics_are_discord_and_system() -> None:
    volatile = {spec.name for spec in full_catalog().topics.values() if spec.volatile}
    assert volatile == {"discord", "system"}
    assert {spec.name for spec in UNMIGRATED_TOPICS if spec.volatile} == {"discord", "system"}


def test_models_match_schema_topic_models() -> None:
    models = full_catalog().models()
    assert models == TOPIC_MODELS
    assert models == {name: spec.model for name, spec in full_catalog().topics.items()}


def test_module_topic_appears_in_models_and_policy() -> None:
    module = sample_module(
        TopicSpec("sample_visible", SampleTopic, lock="visible"),
        TopicSpec("sample_counter", SampleTopic, lock="counter", count=lambda data: data["n"]),
        events=(EventSpec("sample.ping", frozenset({"n"})),),
    )
    catalog = full_catalog((module,))
    models = catalog.models()
    assert models["sample_visible"] is SampleTopic
    assert models["sample_counter"] is SampleTopic
    policy = catalog.privacy()
    assert "sample_visible" in policy.visible
    assert policy.counters["sample_counter"]({"n": 4}) == 4
    assert policy.event_fields["sample.ping"] == frozenset({"n"})
    gate = PrivacyGate(show_counts=True, policy=policy)
    state = TopicState(status=TopicStatus.OK, data={"n": 4})
    assert gate.project_topic("sample_visible", state, active=False) is state
    assert gate.project_topic("sample_counter", state, active=False).data == {"count": 4}


def test_module_topic_without_lock_is_hidden() -> None:
    catalog = full_catalog((sample_module(TopicSpec("sample", SampleTopic)),))
    policy = catalog.privacy()
    assert "sample" in catalog.models()
    assert "sample" not in policy.visible
    assert "sample" not in policy.counters
    state = TopicState(status=TopicStatus.OK, data={"n": 4, "title": SECRET})
    for show_counts in (True, False):
        gate = PrivacyGate(show_counts=show_counts, policy=policy)
        projected = gate.project_topic("sample", state, active=False)
        assert projected.status == TopicStatus.REDACTED
        assert projected.data is None
        assert SECRET not in projected.model_dump_json()


def test_counter_topic_without_count_is_hidden() -> None:
    # `Module` rejects this spec, so the catalog is built from the spec directly.
    catalog = TopicCatalog.build((TopicSpec("sample", SampleTopic, lock="counter", count=None),))
    policy = catalog.privacy()
    assert "sample" not in policy.visible
    assert "sample" not in policy.counters
    state = TopicState(status=TopicStatus.OK, data={"n": 4, "title": SECRET})
    for show_counts in (True, False):
        gate = PrivacyGate(show_counts=show_counts, policy=policy)
        projected = gate.project_topic("sample", state, active=False)
        assert projected.data is None
        assert SECRET not in projected.model_dump_json()


def test_module_event_without_locked_fields_loses_all_fields() -> None:
    catalog = full_catalog((sample_module(events=(EventSpec("sample.ping"),)),))
    policy = catalog.privacy()
    assert "sample.ping" in catalog.events
    assert "sample.ping" not in policy.event_fields
