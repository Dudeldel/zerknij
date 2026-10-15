"""Privacy gate (spec §6): the only exit of data to clients."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import structlog

from zerknij.core.events import Event
from zerknij.core.topics import TopicState, TopicStatus

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class PrivacyPolicy:
    """What passes outside the `active` state (spec §6), built from the topic catalog.

    A topic in `visible` passes in full, a topic in `counters` as `data: {count: N}` (N from its
    function), any other topic is hidden entirely (fail-closed). An event keeps only its fields
    from `event_fields`; an event not in the map loses all fields.
    """

    visible: frozenset[str]
    counters: Mapping[str, Callable[[dict[str, Any]], int]]
    event_fields: Mapping[str, frozenset[str]]


def valid_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_scalar(value: Any) -> bool:
    """JSON scalar (str, int, float, bool); None and containers are dropped."""
    return isinstance(value, str | int | float)


def is_active(session: TopicState | None) -> bool:
    """Content may be sent only when the `active` session state is fresh (`ok`)."""
    return (
        session is not None
        and session.status == TopicStatus.OK
        and session.data is not None
        and session.data.get("state") == "active"
    )


class PrivacyGate:
    def __init__(self, *, show_counts: bool, policy: PrivacyPolicy) -> None:
        self._show_counts = show_counts
        self._policy = policy

    def project_topic(self, name: str, state: TopicState, *, active: bool) -> TopicState:
        if active or name in self._policy.visible:
            return state
        return TopicState(
            status=TopicStatus.REDACTED, updated_at=state.updated_at, data=self._count(name, state)
        )

    def project_event(self, event: Event, *, active: bool) -> Event:
        """Outside `active` keeps only the policy's `event_fields` of the event with scalar values.

        `kind` and the `topic` field in `new_item` pass unchanged, so they must be constants from
        the code, not content.
        """
        if active:
            return event
        keep = self._policy.event_fields.get(event.kind, frozenset())
        data = {
            key: value for key, value in event.data.items() if key in keep and _is_scalar(value)
        }
        if event.kind == "new_item":
            count = event.data.get("count")
            if not valid_count(count):
                count = 1
            data["count"] = count
        return event.model_copy(update={"data": data})

    def _count(self, name: str, state: TopicState) -> dict[str, Any] | None:
        counter = self._policy.counters.get(name)
        if not self._show_counts or counter is None or state.data is None:
            return None
        try:
            count = counter(state.data)
        except Exception as exc:
            # Fail-closed: an exception from the gate would stop the snapshot after locking. Log
            # without the exception text, because it may carry data.
            log.warning("privacy_counter_failed", topic=name, error=type(exc).__name__)
            return None
        if not valid_count(count):
            log.warning("privacy_counter_invalid", topic=name, returned=type(count).__name__)
            return None
        return {"count": count}
