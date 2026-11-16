"""Widget types the core declares: the cross-module ones and the generic ones.

`chats`, `agent_usage` and `agent_sessions` read topics of more than one module. The generic
`list`, `value` and `counter` show a view of any topic; their option `topic` names it, and
whether the view exists is a matter of availability, not of the config.
"""

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import Field

from zerknij.core.model import Strict
from zerknij.core.modules import DefaultPlacement, WidgetSpec, WidgetTopics, fixed_topics

__all__ = ["CORE_WIDGETS", "TOPIC_MAX", "AgentOptions", "TopicOptions"]

# The longest source topic of a generic widget: its view `view.<topic>.counter` (at most 56
# bytes for an ASCII name) fits the display's 64-byte topic names.
TOPIC_MAX = 40


class AgentOptions(Strict):
    agent: Literal["claude", "codex"]


class TopicOptions(Strict):
    topic: str = Field(min_length=1, max_length=TOPIC_MAX)


def _agent_topic(suffix: str) -> WidgetTopics:
    def topics(options: Mapping[str, Any]) -> tuple[str, ...]:
        return (f"{options['agent']}_{suffix}",)

    return topics


def _view_topic(shape: str) -> WidgetTopics:
    def topics(options: Mapping[str, Any]) -> tuple[str, ...]:
        return (f"view.{options['topic']}.{shape}",)

    return topics


CORE_WIDGETS: tuple[WidgetSpec, ...] = (
    WidgetSpec(
        "chats",
        fixed_topics("chat", "discord"),
        (3, 2),
        (6, 4),
        defaults=(DefaultPlacement("comm", 1),),
        icon="forum",
    ),
    WidgetSpec(
        "agent_usage",
        _agent_topic("usage"),
        (3, 2),
        (6, 4),
        AgentOptions,
        defaults=(
            DefaultPlacement("agents", 0, {"agent": "claude"}),
            DefaultPlacement("agents", 2, {"agent": "codex"}),
        ),
        icon="monitoring",
    ),
    WidgetSpec(
        "agent_sessions",
        _agent_topic("sessions"),
        (3, 2),
        (6, 4),
        AgentOptions,
        defaults=(
            DefaultPlacement("agents", 1, {"agent": "claude"}),
            DefaultPlacement("agents", 3, {"agent": "codex"}),
        ),
        icon="smart_toy",
    ),
    WidgetSpec("list", _view_topic("list"), (2, 2), (6, 4), TopicOptions, icon="description"),
    WidgetSpec("value", _view_topic("value"), (1, 1), (3, 2), TopicOptions, icon="star"),
    WidgetSpec(
        "counter", _view_topic("counter"), (1, 1), (2, 2), TopicOptions, icon="receipt_long"
    ),
)
