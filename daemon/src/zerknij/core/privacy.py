"""Privacy gate (spec §6): the only exit of data to clients."""

from collections.abc import Callable
from typing import Any

import structlog

from zerknij.core.events import Event
from zerknij.core.topics import TopicState, TopicStatus

log = structlog.get_logger(__name__)

VISIBLE_TOPICS = frozenset({"clock", "session", "weather", "health"})

# Topic -> function computing N for `data: {count: N}` outside the `active` state (spec §6). Later
# stages add their topics here. A topic outside VISIBLE_TOPICS and COUNTERS is hidden entirely
# (fail-closed).
COUNTERS: dict[str, Callable[[dict[str, Any]], int]] = {
    # Number of all tickets (sum of `counts`), not the length of the trimmed `issues` list.
    "jira": lambda data: sum(data["counts"].values()),
    # Number of PRs in the topic (across all repos from the config).
    "bitbucket": lambda data: len(data["reviews"]),
    # M3 (Google): N from `data`, i.e. after lists are trimmed to `api.max_items`.
    "calendar": lambda data: len(data["events"]),
    "chat": lambda data: data["unread_total"],
    "tasks": lambda data: len(data["tasks"]),
    "claude_sessions": lambda data: len(data["sessions"]),
    # M4: sum of unread counts from the tab titles of both messengers.
    "messengers": lambda data: _messengers_count(data),
    # Discord: the last counter from LauncherEntry, without it the sum of the conversations'
    # `unread`.
    "discord": lambda data: data["unread"],
    # M5 (Thunderbird): sum of unread in the Odebrane (Inbox) folders of the accounts from the
    # config.
    "mail": lambda data: data["unread_total"],
}


def _messengers_count(data: dict[str, Any]) -> int:
    """Sum of `unread` of both messengers; a component that is not a number ≥ 0 invalidates the
    counter.
    """
    parts = [data["messenger"]["unread"], data["whatsapp"]["unread"]]
    if not all(_valid_count(part) for part in parts):
        raise ValueError("messengers: niepoprawny unread")
    return sum(parts)


# Event fields kept outside the `active` state; an event not in the map loses all fields.
EVENT_FIELDS_WHEN_LOCKED: dict[str, frozenset[str]] = {
    "session.changed": frozenset({"state"}),
    "new_item": frozenset({"topic", "count"}),
    "meeting.soon": frozenset({"starts_in_s"}),
    "macro.finished": frozenset({"id", "ok"}),
}


def _valid_count(value: object) -> bool:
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
    def __init__(self, *, show_counts: bool) -> None:
        self._show_counts = show_counts

    def project_topic(self, name: str, state: TopicState, *, active: bool) -> TopicState:
        if active or name in VISIBLE_TOPICS:
            return state
        return TopicState(
            status=TopicStatus.REDACTED, updated_at=state.updated_at, data=self._count(name, state)
        )

    def project_event(self, event: Event, *, active: bool) -> Event:
        """Outside `active` keeps only the fields from `EVENT_FIELDS_WHEN_LOCKED` with scalar
        values.

        `kind` and the `topic` field in `new_item` pass unchanged, so they must be constants from
        the code, not content.
        """
        if active:
            return event
        keep = EVENT_FIELDS_WHEN_LOCKED.get(event.kind, frozenset())
        data = {
            key: value for key, value in event.data.items() if key in keep and _is_scalar(value)
        }
        if event.kind == "new_item":
            count = event.data.get("count")
            if not _valid_count(count):
                count = 1
            data["count"] = count
        return event.model_copy(update={"data": data})

    def _count(self, name: str, state: TopicState) -> dict[str, Any] | None:
        counter = COUNTERS.get(name)
        if not self._show_counts or counter is None or state.data is None:
            return None
        try:
            count = counter(state.data)
        except Exception as exc:
            # Fail-closed: an exception from the gate would stop the snapshot after locking. Log
            # without the exception text, because it may carry data.
            log.warning("privacy_counter_failed", topic=name, error=type(exc).__name__)
            return None
        if not _valid_count(count):
            log.warning("privacy_counter_invalid", topic=name, returned=type(count).__name__)
            return None
        return {"count": count}
