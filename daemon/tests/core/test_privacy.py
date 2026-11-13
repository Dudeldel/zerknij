import json
from pathlib import Path
from typing import Any

import pytest

from tests.helpers.clock import FakeClock
from zerknij.catalog import full_catalog
from zerknij.core.events import Event
from zerknij.core.modules import Module
from zerknij.core.privacy import PrivacyGate, PrivacyPolicy, is_active
from zerknij.core.topics import ErrorKind, TopicError, TopicState, TopicStatus
from zerknij.core.views import VIEW_PREFIX, view_topic
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE

NOW = FakeClock().now()
SECRET = "SEKRET-DEMO-40005"
POLICY = full_catalog().privacy()
# All topics outside the visible ones from the whole spec (§5.4).
CONTENT_TOPICS = [
    "jira",
    "bitbucket",
    "mail",
    "chat",
    "calendar",
    "tasks",
    "messengers",
    "discord",
    "claude_usage",
    "claude_sessions",
    "codex_usage",
    "codex_sessions",
    "media",
    "mic",
    "macros",
]


def ok(data: dict[str, Any]) -> TopicState:
    return TopicState(status=TopicStatus.OK, updated_at=NOW, data=data)


def test_is_active_requires_fresh_active_state() -> None:
    assert is_active(ok({"state": "active"}))
    stale_error = TopicError(kind=ErrorKind.UNAVAILABLE, message="x", since=NOW)
    assert not is_active(
        TopicState(status=TopicStatus.STALE, data={"state": "active"}, error=stale_error)
    )
    for state in ("locked", "suspending", "logging_out", "unknown"):
        assert not is_active(ok({"state": state}))
    assert not is_active(None)
    # Other statuses
    assert not is_active(
        TopicState(status=TopicStatus.ERROR, data={"state": "active"}, error=stale_error)
    )
    assert not is_active(
        TopicState(status=TopicStatus.DISABLED, data={"state": "active"}, error=stale_error)
    )
    assert not is_active(TopicState(status=TopicStatus.REDACTED, data={"state": "active"}))
    # No data
    assert not is_active(TopicState(status=TopicStatus.OK, data=None))
    # No state key
    assert not is_active(ok({}))
    # Different letter case
    assert not is_active(ok({"state": "ACTIVE"}))


def test_visible_topics_spec() -> None:
    # Plus the views of visible topics (`test_pinned_rule_a_view_has_its_sources_lock`).
    assert POLICY.visible == {
        "clock",
        "session",
        "weather",
        "health",
        "layout",
        "view.weather.value",
    }


def test_active_passes_everything_unchanged() -> None:
    state = ok({"subject": SECRET})
    assert (
        PrivacyGate(show_counts=True, policy=POLICY).project_topic("mail", state, active=True)
        is state
    )


@pytest.mark.parametrize("name", sorted(POLICY.visible))
def test_visible_topics_pass_when_locked(name: str) -> None:
    state = ok({"x": 1})
    assert (
        PrivacyGate(show_counts=True, policy=POLICY).project_topic(name, state, active=False)
        is state
    )


@pytest.mark.parametrize("name", CONTENT_TOPICS)
@pytest.mark.parametrize("show_counts", [True, False])
def test_locked_topics_never_leak_content(name: str, show_counts: bool) -> None:
    state = ok({"title": SECRET, "items": [{"subject": SECRET}], "unread_total": 2})
    projected = PrivacyGate(show_counts=show_counts, policy=POLICY).project_topic(
        name, state, active=False
    )
    assert projected.status == TopicStatus.REDACTED
    assert projected.error is None
    assert SECRET not in projected.model_dump_json()
    # Without a counter or with show_counts=False, data must be exactly None.
    if not show_counts or name not in POLICY.counters:
        assert projected.data is None


def test_media_topic_is_redacted_with_no_data_when_locked() -> None:
    """`media` topic (track titles) outside `active`: `redacted` and `data: null` (M7, §6)."""
    state = ok(
        {
            "available": True,
            "player": "spotify",
            "status": "playing",
            "title": SECRET,
            "artist": SECRET,
            "album": SECRET,
            "art_url": f"https://i.example.invalid/{SECRET}",
        }
    )
    projected = PrivacyGate(show_counts=True, policy=POLICY).project_topic(
        "media", state, active=False
    )
    assert projected.status == TopicStatus.REDACTED
    assert projected.data is None
    assert SECRET not in projected.model_dump_json()


def mail_counter_policy(counter: Any) -> PrivacyPolicy:
    return PrivacyPolicy(visible=frozenset(), counters={"mail": counter}, event_fields={})


def test_counter_topic_shows_only_count() -> None:
    policy = mail_counter_policy(lambda data: data["unread_total"])
    state = ok({"unread_total": 3, "messages": [{"subject": SECRET}]})
    shown = PrivacyGate(show_counts=True, policy=policy).project_topic("mail", state, active=False)
    assert shown.data == {"count": 3}
    hidden = PrivacyGate(show_counts=False, policy=policy).project_topic(
        "mail", state, active=False
    )
    assert hidden.data is None


@pytest.mark.parametrize(
    ("label", "counter", "data", "expected_data"),
    [
        ("KeyError", lambda d: d["missing"], {}, None),
        ("AttributeError", lambda d: d["m"].get("x"), {"m": None}, None),
        ("IndexError", lambda d: d["x"][0], {"x": []}, None),
        ("returns list", lambda d: d["messages"], {"messages": [{"subject": SECRET}]}, None),
        ("returns str", lambda d: d["u"], {"u": SECRET}, None),
        ("returns True", lambda d: True, {}, None),
        ("returns -1", lambda d: -1, {}, None),
        ("returns 2.0", lambda d: 2.0, {}, None),
        ("returns 3", lambda d: 3, {}, {"count": 3}),
    ],
)
def test_broken_counter_hides_count(
    label: str,
    counter: Any,
    data: dict[str, Any],
    expected_data: Any,
) -> None:
    gate = PrivacyGate(show_counts=True, policy=mail_counter_policy(counter))
    projected = gate.project_topic("mail", ok(data), active=False)
    assert projected.data == expected_data, f"Failed for {label}"


def test_redacted_shape_drops_error_field() -> None:
    """Redaction always yields a clean TopicState, without an error field."""
    # stale state with an error carrying content
    error_with_secret = TopicError(
        kind=ErrorKind.UNAVAILABLE, message=f"Error: {SECRET}", since=NOW
    )
    stale_state = TopicState(
        status=TopicStatus.STALE, data={"x": 1}, error=error_with_secret, updated_at=NOW
    )
    projected = PrivacyGate(show_counts=False, policy=POLICY).project_topic(
        "mail", stale_state, active=False
    )
    assert projected.status == TopicStatus.REDACTED
    assert projected.updated_at == NOW
    assert projected.data is None
    assert projected.error is None

    # error state with an error carrying content
    error_state = TopicState(status=TopicStatus.ERROR, updated_at=NOW, error=error_with_secret)
    projected = PrivacyGate(show_counts=False, policy=POLICY).project_topic(
        "mail", error_state, active=False
    )
    assert projected.status == TopicStatus.REDACTED
    assert projected.updated_at == NOW
    assert projected.data is None
    assert projected.error is None


def event(kind: str, data: dict[str, Any]) -> Event:
    return Event(kind=kind, at=NOW, data=data)


@pytest.mark.parametrize(
    ("kind", "data", "expected"),
    [
        ("new_item", {"topic": "mail", "id": "1", "title": SECRET}, {"topic": "mail", "count": 1}),
        ("new_item", {"topic": "mail", "count": 7}, {"topic": "mail", "count": 7}),
        ("new_item", {"topic": "mail", "count": None}, {"topic": "mail", "count": 1}),
        ("new_item", {"topic": "mail", "count": [SECRET]}, {"topic": "mail", "count": 1}),
        ("new_item", {"topic": "mail", "count": SECRET}, {"topic": "mail", "count": 1}),
        ("new_item", {"topic": "mail", "count": True}, {"topic": "mail", "count": 1}),
        ("claude.finished", {"session_id": "s", "project": "demo"}, {}),
        ("session.changed", {"state": "locked"}, {"state": "locked"}),
        (
            "meeting.soon",
            {"event_id": "e", "title": SECRET, "starts_in_s": 60},
            {"starts_in_s": 60},
        ),
        (
            "meeting.soon",
            {"event_id": "e", "starts_in_s": {"title": SECRET}},
            {},
        ),
        (
            "macro.finished",
            {"id": "startup", "ok": True, "result": {"x": SECRET}},
            {"id": "startup", "ok": True},
        ),
        (
            "macro.finished",
            {"id": {"x": SECRET}, "ok": True},
            {"ok": True},
        ),
        ("meet.autojoin_failed", {"event_id": "e", "reason": SECRET}, {}),
    ],
)
def test_event_projection_when_locked(
    kind: str, data: dict[str, Any], expected: dict[str, Any]
) -> None:
    original = event(kind, data)
    projected = PrivacyGate(show_counts=True, policy=POLICY).project_event(original, active=False)
    assert projected.data == expected
    # kind and at unchanged
    assert projected.kind == original.kind
    assert projected.at == original.at
    # Original event data unchanged
    assert original.data == data


def test_event_passes_unchanged_when_active() -> None:
    original = event("new_item", {"topic": "mail", "id": "1", "title": SECRET})
    assert (
        PrivacyGate(show_counts=True, policy=POLICY).project_event(original, active=True)
        is original
    )


GOOGLE_DATA: dict[str, dict[str, Any]] = {
    "chat": {
        "unread_total": 7,
        "spaces": [
            {
                "id": "spaces/AAA",
                "name": SECRET,
                "kind": "dm",
                "unread": 7,
                "last": {"sender": SECRET, "text": SECRET, "at": "2026-10-01T10:00:00+02:00"},
                "url": f"https://chat.google.com/dm/{SECRET}",
            }
        ],
    },
    "calendar": {
        "events": [
            {
                "id": f"e{i}",
                "title": SECRET,
                "start": "2026-10-01T10:00:00+02:00",
                "end": "2026-10-01T10:30:00+02:00",
                "meet_url": f"https://meet.google.com/{SECRET}",
                "organizer": SECRET,
                "my_response": "accepted",
                "ongoing": False,
            }
            for i in range(3)
        ],
        "next_id": "e0",
    },
    "tasks": {
        "tasks": [
            {
                "id": f"l1/t{i}",
                "list_id": "l1",
                "list_title": SECRET,
                "title": SECRET,
                "due": "2026-10-02",
                "notes_preview": SECRET,
            }
            for i in range(2)
        ]
    },
}


@pytest.mark.parametrize(("name", "count"), [("chat", 7), ("calendar", 3), ("tasks", 2)])
def test_google_topics_show_only_count_when_locked(name: str, count: int) -> None:
    projected = PrivacyGate(show_counts=True, policy=POLICY).project_topic(
        name, ok(GOOGLE_DATA[name]), active=False
    )
    assert projected.status == TopicStatus.REDACTED
    assert projected.data == {"count": count}
    assert SECRET not in json.dumps(projected.model_dump(mode="json"))


@pytest.mark.parametrize("name", ["chat", "calendar", "tasks"])
def test_google_topics_hide_count_when_disabled(name: str) -> None:
    projected = PrivacyGate(show_counts=False, policy=POLICY).project_topic(
        name, ok(GOOGLE_DATA[name]), active=False
    )
    assert projected.data is None


@pytest.mark.parametrize("data", [{"unread_total": "7", "spaces": []}, {"spaces": []}])
def test_chat_counter_fails_closed(data: dict[str, Any]) -> None:
    projected = PrivacyGate(show_counts=True, policy=POLICY).project_topic(
        "chat", ok(data), active=False
    )
    assert projected.data is None


def claude_sessions_state(count: int) -> TopicState:
    return ok(
        {
            "sessions": [
                {
                    "id": f"sesja-{SECRET}-{index}",
                    "project": f"projekt-{SECRET}-{index}",
                    "cwd": f"/home/u/{SECRET}/{index}",
                    "state": "working",
                    "since": NOW.isoformat(),
                }
                for index in range(count)
            ]
        }
    )


def test_claude_sessions_locked_shows_only_the_count() -> None:
    projected = PrivacyGate(show_counts=True, policy=POLICY).project_topic(
        "claude_sessions", claude_sessions_state(3), active=False
    )
    assert projected.status == TopicStatus.REDACTED
    assert projected.data == {"count": 3}
    dumped = projected.model_dump_json()
    for leaked in ("sesja-", "projekt-", "/home/u", SECRET, '"id"', '"cwd"', '"project"'):
        assert leaked not in dumped


def test_claude_sessions_hidden_without_show_counts() -> None:
    projected = PrivacyGate(show_counts=False, policy=POLICY).project_topic(
        "claude_sessions", claude_sessions_state(3), active=False
    )
    assert projected.status == TopicStatus.REDACTED
    assert projected.data is None


def test_claude_sessions_empty_topic_counts_zero() -> None:
    projected = PrivacyGate(show_counts=True, policy=POLICY).project_topic(
        "claude_sessions", claude_sessions_state(0), active=False
    )
    assert projected.data == {"count": 0}


def test_claude_needs_input_event_loses_all_fields_when_locked() -> None:
    original = event("claude.needs_input", {"session_id": "s1", "project": SECRET})
    projected = PrivacyGate(show_counts=True, policy=POLICY).project_event(original, active=False)
    assert projected.data == {}


def claude_usage_state() -> TopicState:
    window = {"used_pct": 23.0, "resets_at": "2026-09-29T16:00:00+02:00"}
    totals = {"tokens": 40005, "cost_usd": 4.0005}
    return ok(
        {
            "session_5h": window,
            "weekly": {**window, "used_pct": 42.0},
            "stats": {"today": totals, "month": totals},
        }
    )


@pytest.mark.parametrize("show_counts", [True, False])
def test_claude_usage_locked_is_fully_hidden(show_counts: bool) -> None:
    projected = PrivacyGate(show_counts=show_counts, policy=POLICY).project_topic(
        "claude_usage", claude_usage_state(), active=False
    )
    assert projected.model_dump(mode="json", include={"status", "data"}) == {
        "status": "redacted",
        "data": None,
    }
    dumped = projected.model_dump_json()
    for leaked in ("23.0", "42.0", "40005", "session_5h", "stats"):
        assert leaked not in dumped


def test_mic_locked_is_fully_hidden() -> None:
    state = ok({"muted": True, "source": SECRET})
    for show_counts in (True, False):
        projected = PrivacyGate(show_counts=show_counts, policy=POLICY).project_topic(
            "mic", state, active=False
        )
        assert projected.model_dump(mode="json", include={"status", "data"}) == {
            "status": "redacted",
            "data": None,
        }
        assert SECRET not in projected.model_dump_json()


def test_system_locked_is_fully_hidden() -> None:
    state = ok(
        {
            "cpu": {"pct": 23, "history": [None, 23]},
            "processes": {"top_cpu": [{"name": SECRET, "cpu_pct": 9}], "top_memory": []},
        }
    )
    for show_counts in (True, False):
        projected = PrivacyGate(show_counts=show_counts, policy=POLICY).project_topic(
            "system", state, active=False
        )
        assert projected.status == TopicStatus.REDACTED
        assert projected.data is None
        assert SECRET not in projected.model_dump_json()
    assert "system" not in POLICY.counters


DISCORD_DATA = {
    "running": True,
    "unread": 5,
    "conversations": [
        {
            "id": "efef2f90929703ff",
            "name": SECRET,
            "kind": "dm",
            "unread": 1,
            "last": {"sender": SECRET, "text": SECRET, "at": "2026-10-06T09:38:10+02:00"},
        }
    ],
}


def test_discord_shows_only_unread_when_locked() -> None:
    projected = PrivacyGate(show_counts=True, policy=POLICY).project_topic(
        "discord", ok(DISCORD_DATA), active=False
    )
    assert projected.status == TopicStatus.REDACTED
    assert projected.data == {"count": 5}
    assert SECRET not in projected.model_dump_json()
    hidden = PrivacyGate(show_counts=False, policy=POLICY).project_topic(
        "discord", ok(DISCORD_DATA), active=False
    )
    assert hidden.status == TopicStatus.REDACTED
    assert hidden.data is None


# Pinned lock policy of the whole catalog. A change here changes what leaves the daemon while the
# session is not `active`, so it must be deliberate.
PINNED_VISIBLE = {"clock", "session", "weather", "health", "layout"}
# Counter topic -> its count on the topic's data in `protocol/samples/snapshot_active.json`.
PINNED_COUNTS = {
    "jira": 9,
    "bitbucket": 4,
    "calendar": 5,
    "chat": 6,
    "tasks": 5,
    "claude_sessions": 3,
    "codex_sessions": 3,
    "messengers": 3,
    "discord": 5,
    "mail": 27,
}
PINNED_HIDDEN = {"claude_usage", "codex_usage", "media", "mic", "macros", "system"}
PINNED_EVENT_FIELDS = {
    "session.changed": frozenset({"state"}),
    "new_item": frozenset({"topic", "count"}),
    "meeting.soon": frozenset({"starts_in_s"}),
    "macro.finished": frozenset({"id", "ok"}),
}
SAMPLES = Path(__file__).resolve().parents[2] / "protocol" / "samples"


def test_pinned_policy_of_full_catalog() -> None:
    catalog = full_catalog()
    policy = catalog.privacy()
    views = {name for name in catalog.topics if name.startswith(VIEW_PREFIX)}
    assert policy.visible - views == PINNED_VISIBLE
    assert set(policy.counters) - views == set(PINNED_COUNTS)
    assert set(catalog.topics) - views - policy.visible - set(policy.counters) == PINNED_HIDDEN
    assert dict(policy.event_fields) == PINNED_EVENT_FIELDS
    snapshot = json.loads((SAMPLES / "snapshot_active.json").read_text(encoding="utf-8"))
    for name, count in PINNED_COUNTS.items():
        assert policy.counters[name](snapshot["topics"][name]["data"]) == count, name
    # The snapshot has WhatsApp's `unread` at 0; both parts non-zero pin the sum.
    messengers = {"messenger": {"unread": 2}, "whatsapp": {"unread": 5}}
    assert policy.counters["messengers"](messengers) == 7


@pytest.mark.parametrize("modules", [BUILTIN_MODULES, (*BUILTIN_MODULES, TEMPLATE_MODULE)])
def test_pinned_rule_a_view_has_its_sources_lock(modules: tuple[Module[Any, Any], ...]) -> None:
    """Views are pinned by a rule, not one by one: every `view.<topic>.<shape>` is a declared view
    of a declared topic, and passes while locked exactly as its source does (a counter source's
    view shows the count the publisher copied from the source)."""
    catalog = full_catalog(modules)
    policy = catalog.privacy()
    declared = {
        view_topic(spec.name, shape): spec
        for spec in catalog.topics.values()
        for shape in spec.views
    }
    views = {name for name in catalog.topics if name.startswith(VIEW_PREFIX)}
    assert views == set(declared)
    assert "view.weather.value" in views
    for name, source in declared.items():
        view = catalog.topics[name]
        assert view.lock == source.lock, name
        assert view.volatile, name
        assert view.views == {}, name
        assert (name in policy.visible) == (source.name in policy.visible), name
        assert (name in policy.counters) == (source.name in policy.counters), name
        if name in policy.counters:
            assert policy.counters[name]({"count": 4, "items": [SECRET]}) == 4
            with pytest.raises(KeyError):
                policy.counters[name]({"items": [SECRET]})


@pytest.mark.parametrize("unread", [-1, "3", True, None])
def test_pinned_messengers_counter_rejects_invalid_unread(unread: Any) -> None:
    counter = full_catalog().privacy().counters["messengers"]
    with pytest.raises(ValueError):
        counter({"messenger": {"unread": unread}, "whatsapp": {"unread": 1}})
