"""Protocol message samples in `protocol/samples/` (source of truth for display client tests)."""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from tests.test_app import NO_BUS, make_daemon
from zerknij import __version__
from zerknij.api.protocol import ServerMessage, server_message_adapter
from zerknij.api.schema import TOPIC_MODELS
from zerknij.catalog import full_catalog
from zerknij.core.events import Event
from zerknij.core.preview import preview
from zerknij.core.privacy import PrivacyGate
from zerknij.core.topics import TopicState
from zerknij.core.views import CounterView, ListView
from zerknij.layout.config import LayoutConfig, ScreenConfig, WidgetConfig
from zerknij.layout.model import LayoutCarousel, LayoutData
from zerknij.layout.resolve import resolve
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE
from zerknij.modules.macros.look import MACRO_COLORS, MACRO_ICONS
from zerknij.modules.macros.standup import (
    StandupCommit,
    StandupIssue,
    StandupPush,
    standup_text,
)

pytestmark = pytest.mark.linux_only

SAMPLES = Path(__file__).resolve().parents[1] / "protocol" / "samples"
FILES = sorted(SAMPLES.glob("*.json"))
PREVIEW_CHARS = 140

# The samples' `clock`: Tuesday 2026-10-06 09:41 (+02:00).
EPOCH = 1791272460

REQUIRED_EVENT_KINDS = set(full_catalog().privacy().event_fields) | {
    "meet.autojoin_failed",
    "claude.finished",
    "claude.needs_input",
    "codex.finished",
    "codex.needs_input",
}


def load(name: str) -> dict[str, Any]:
    data = json.loads((SAMPLES / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def parse(name: str) -> ServerMessage:
    return server_message_adapter.validate_python(load(name))


def strings(value: Any) -> list[tuple[str, str]]:
    """All texts (with the key name) from nested JSON."""
    found: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str):
                found.append((key, item))
            else:
                found += strings(item)
    elif isinstance(value, list):
        for item in value:
            found += strings(item)
    return found


def topic_data(model: type[BaseModel], data: dict[str, Any]) -> None:
    """Topic data matching the model and with no fields outside the model (lossless round-trip)."""
    parsed = model.model_validate(data)
    assert parsed.model_dump(mode="json") == data


def test_samples_exist() -> None:
    assert len(FILES) == 52


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_every_file_is_a_valid_server_message(path: Path) -> None:
    raw = path.read_text(encoding="utf-8")
    assert raw.endswith("\n")
    data = json.loads(raw)
    # Indent 2 and Polish characters without `\u`: the file looks like `json.dumps(indent=2)`.
    assert raw == json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    message = server_message_adapter.validate_python(data)
    # The daemon always sends all fields (also `null`): so does the sample.
    assert server_message_adapter.dump_python(message, mode="json") == data


def test_hello_lists_all_topics_in_daemon_order(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        order = daemon.store.names()
    finally:
        daemon.db.close()
    hello = load("hello.json")
    assert hello["type"] == "hello"
    assert hello["daemon"] == __version__
    assert hello["topics"] == order
    assert set(hello["topics"]) == set(TOPIC_MODELS)
    assert len(hello["topics"]) == 22


def test_snapshot_active_has_every_topic_ok() -> None:
    snapshot = load("snapshot_active.json")
    assert snapshot["type"] == "snapshot"
    assert list(snapshot["topics"]) == load("hello.json")["topics"]
    assert set(snapshot["topics"]) == set(TOPIC_MODELS)
    for name, state in snapshot["topics"].items():
        assert state["status"] == "ok", name
        topic_data(TOPIC_MODELS[name], state["data"])
    assert snapshot["topics"]["session"]["data"]["state"] == "active"
    clock = snapshot["topics"]["clock"]["data"]
    assert clock["epoch"] == EPOCH
    assert clock["iso"] == "2026-10-06T09:41:00+02:00"
    assert clock["weekday"] == "wtorek"


@pytest.mark.parametrize("name", sorted(TOPIC_MODELS))
def test_topic_ok_sample(name: str) -> None:
    message = load(f"topic_{name}_ok.json")
    assert message["type"] == "topic"
    assert message["name"] == name
    assert message["state"]["status"] == "ok"
    assert message["state"]["error"] is None
    topic_data(TOPIC_MODELS[name], message["state"]["data"])
    # The same state as in the snapshot: the display has the same data from both paths.
    assert message["state"] == load("snapshot_active.json")["topics"][name]


def test_codex_usage_weekly_only_sample() -> None:
    message = load("topic_codex_usage_weekly_only.json")
    assert (message["name"], message["state"]["status"]) == ("codex_usage", "ok")
    assert message["state"]["error"] is None
    data = message["state"]["data"]
    topic_data(TOPIC_MODELS["codex_usage"], data)
    assert data["five_hour"] is None
    assert data["weekly"] == load("topic_codex_usage_ok.json")["state"]["data"]["weekly"]


def test_topic_stale_sample_has_data_and_error() -> None:
    message = load("topic_mail_stale.json")
    state = message["state"]
    assert (message["name"], state["status"]) == ("mail", "stale")
    assert state["error"]["kind"] and state["error"]["message"] and state["error"]["since"]
    topic_data(TOPIC_MODELS["mail"], state["data"])
    # `updated_at` is the last successful read, earlier than the start of the error.
    assert state["updated_at"] < state["error"]["since"]


def test_topic_error_disabled_unavailable_samples() -> None:
    error = load("topic_chat_error.json")
    assert (error["name"], error["state"]["status"]) == ("chat", "error")
    assert error["state"]["data"] is None
    assert error["state"]["error"]["kind"] in {"auth", "network", "rate_limit", "unavailable"}

    disabled = load("topic_tasks_disabled.json")
    assert (disabled["name"], disabled["state"]["status"]) == ("tasks", "disabled")
    assert disabled["state"]["data"] is None
    assert disabled["state"]["error"]["kind"] == "config"

    media = load("topic_media_unavailable.json")
    assert (media["name"], media["state"]["status"]) == ("media", "ok")
    topic_data(TOPIC_MODELS["media"], media["state"]["data"])
    assert media["state"]["data"]["available"] is False


def test_snapshot_locked_matches_privacy_gate_projection() -> None:
    active = load("snapshot_active.json")
    locked = load("snapshot_locked.json")
    assert list(locked["topics"]) == list(active["topics"])
    gate = PrivacyGate(show_counts=True, policy=full_catalog().privacy())
    for name, raw in active["topics"].items():
        if name == "session":
            continue
        projected = gate.project_topic(name, TopicState.model_validate(raw), active=False)
        assert locked["topics"][name] == projected.model_dump(mode="json"), name
    session = locked["topics"]["session"]
    assert session["status"] == "ok"
    assert session["data"]["state"] == "locked"
    topic_data(TOPIC_MODELS["session"], session["data"])


def test_snapshot_locked_counts_and_nulls() -> None:
    topics = load("snapshot_locked.json")["topics"]
    for name in ("jira", "bitbucket", "mail", "chat", "calendar", "tasks", "messengers", "discord"):
        assert topics[name]["status"] == "redacted"
        assert set(topics[name]["data"]) == {"count"}
        assert isinstance(topics[name]["data"]["count"], int)
    assert topics["claude_sessions"]["data"]["count"] == 3
    assert topics["codex_sessions"]["data"]["count"] == 3
    for name in ("claude_usage", "codex_usage", "media", "mic", "system", "macros"):
        assert topics[name] == {
            "status": "redacted",
            "updated_at": load("snapshot_active.json")["topics"][name]["updated_at"],
            "error": None,
            "data": None,
        }
    for name in ("clock", "weather", "health"):
        assert topics[name] == load("snapshot_active.json")["topics"][name]


# The `data` fields of each event according to its emitters (reminders, claude_sessions,
# codex_sessions, macros engine, modules/browser hub, new_items, session).
EVENT_KEYS = {
    "event_new_item.json": ("new_item", {"topic", "id", "title"}),
    "event_new_item_count.json": ("new_item", {"topic", "count"}),
    "event_new_item_discord.json": ("new_item", {"topic", "id", "title"}),
    "event_meeting_soon.json": ("meeting.soon", {"event_id", "title", "starts_in_s"}),
    "event_claude_finished.json": ("claude.finished", {"session_id", "project"}),
    "event_claude_needs_input.json": ("claude.needs_input", {"session_id", "project"}),
    "event_codex_finished.json": ("codex.finished", {"session_id", "project"}),
    "event_codex_needs_input.json": ("codex.needs_input", {"session_id", "project"}),
    "event_macro_finished.json": ("macro.finished", {"id", "ok", "result"}),
    "event_meet_autojoin_failed.json": ("meet.autojoin_failed", {"event_id", "reason"}),
    "event_session_changed.json": ("session.changed", {"state"}),
    "event_meeting_soon_locked.json": ("meeting.soon", {"starts_in_s"}),
    "event_macro_finished_locked.json": ("macro.finished", {"id", "ok"}),
}


def test_events_cover_every_kind() -> None:
    assert {p.name for p in FILES if p.name.startswith("event_")} == set(EVENT_KEYS)
    kinds = {load(name)["kind"] for name in EVENT_KEYS}
    assert REQUIRED_EVENT_KINDS <= kinds


@pytest.mark.parametrize("name", sorted(EVENT_KEYS))
def test_event_data_keys_match_emitters(name: str) -> None:
    kind, keys = EVENT_KEYS[name]
    message = load(name)
    assert message["kind"] == kind
    assert set(message["data"]) == keys


def test_event_values_are_consistent_with_topics() -> None:
    topics = load("snapshot_active.json")["topics"]
    event_ids = {e["id"] for e in topics["calendar"]["data"]["events"]}
    sessions = {s["id"]: s for s in topics["claude_sessions"]["data"]["sessions"]}
    macro_ids = {m["id"] for m in topics["macros"]["data"]["macros"]}
    soon = load("event_meeting_soon.json")["data"]
    assert soon["event_id"] in event_ids
    assert isinstance(soon["starts_in_s"], int) and soon["starts_in_s"] > 0
    assert load("event_meet_autojoin_failed.json")["data"]["event_id"] in event_ids
    finished = load("event_claude_finished.json")["data"]
    assert sessions[finished["session_id"]]["state"] == "done"
    assert sessions[finished["session_id"]]["project"] == finished["project"]
    needs = load("event_claude_needs_input.json")["data"]
    assert sessions[needs["session_id"]]["state"] == "waiting_input"
    codex = {s["id"]: s for s in topics["codex_sessions"]["data"]["sessions"]}
    for name, state in (
        ("event_codex_finished.json", "done"),
        ("event_codex_needs_input.json", "waiting_input"),
    ):
        data = load(name)["data"]
        assert codex[data["session_id"]]["state"] == state, name
        assert codex[data["session_id"]]["project"] == data["project"], name
    assert load("event_macro_finished.json")["data"]["id"] in macro_ids
    assert load("event_new_item.json")["data"]["topic"] in topics
    discord = load("event_new_item_discord.json")["data"]
    conversations = {c["id"]: c for c in topics["discord"]["data"]["conversations"]}
    assert discord["topic"] == "discord"
    assert conversations[discord["id"]]["name"] == discord["title"]
    assert load("event_session_changed.json")["data"]["state"] == "locked"


@pytest.mark.parametrize(
    ("full", "locked"),
    [
        ("event_meeting_soon.json", "event_meeting_soon_locked.json"),
        ("event_macro_finished.json", "event_macro_finished_locked.json"),
        ("event_new_item.json", None),
        ("event_claude_finished.json", None),
        ("event_codex_finished.json", None),
        ("event_codex_needs_input.json", None),
    ],
)
def test_locked_event_matches_privacy_gate(full: str, locked: str | None) -> None:
    raw = load(full)
    event = Event(kind=raw["kind"], at=datetime.fromisoformat(raw["at"]), data=raw["data"])
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_event(
        event, active=False
    )
    if locked is None:
        # No locked sample: only checking that the gate strips the content.
        assert "title" not in projected.data and "session_id" not in projected.data
        return
    expected = load(locked)
    assert projected.kind == expected["kind"]
    assert projected.data == expected["data"]
    assert projected.at == datetime.fromisoformat(expected["at"])


@pytest.mark.parametrize(
    "path", [p for p in FILES if p.name.startswith("event_")], ids=lambda p: p.name
)
def test_event_sample_is_an_event_at_the_sample_time(path: Path) -> None:
    message = load(path.name)
    assert message["type"] == "event"
    assert message["at"].endswith("+02:00")
    assert message["at"].startswith("2026-10-06T")


def test_action_results() -> None:
    ok = load("action_result_ok.json")
    assert ok["ok"] is True and ok["error"] is None
    transitions = ok["result"]["transitions"]
    assert len(transitions) == 3
    assert all(set(item) == {"id", "name", "to_status"} for item in transitions)
    assert ok["result"]["key"].startswith("DEMO-")

    standup = load("action_result_standup.json")
    assert standup["ok"] is True and standup["error"] is None
    assert standup["result"]["text"]
    assert standup["result"]["warnings"]
    assert "Uwagi:" in standup["result"]["text"]
    assert set(standup["result"]) == {
        "since",
        "done",
        "in_progress",
        "pushes",
        "warnings",
        "text",
    }

    failed = load("action_result_error.json")
    assert failed["ok"] is False and failed["result"] is None
    assert failed["error"]["code"] == "locked"
    assert failed["error"]["message"] == "Komputer jest zablokowany"
    ids = {load(name)["id"] for name in ("action_result_ok.json", "action_result_standup.json")}
    assert len(ids | {failed["id"]}) == 3


def test_error_sample() -> None:
    error = load("error.json")
    assert error["type"] == "error"
    assert error["code"] == "bad_message"


def test_edge_cases_in_data() -> None:
    all_text = [pair for path in FILES for pair in strings(load(path.name))]
    joined = "".join(text for _, text in all_text)
    assert all(letter in joined for letter in "ąćęłńóśźż")
    assert any(len(text) == PREVIEW_CHARS for _, text in all_text)
    # Multibyte text of exactly 140 characters: longer in bytes, ends with non-ASCII.
    assert any(
        len(text) == PREVIEW_CHARS and len(text.encode()) > PREVIEW_CHARS and not text[-1].isascii()
        for _, text in all_text
    )
    # Text previews do not exceed 140 characters (spec §5.4).
    active = load("snapshot_active.json")["topics"]
    previews = (
        [space["last"]["text"] for space in active["chat"]["data"]["spaces"] if space["last"]]
        + [
            task["notes_preview"]
            for task in active["tasks"]["data"]["tasks"]
            if task["notes_preview"] is not None
        ]
        + [
            conversation["last"]["text"]
            for conversation in active["discord"]["data"]["conversations"]
        ]
    )
    assert previews
    # The preview is already truncated the way the daemon does it: `preview` changes nothing in it.
    assert all(preview(text) == text and len(text) <= PREVIEW_CHARS for text in previews)
    truncated = [text for text in previews if text.endswith("…")]
    assert truncated
    # Truncation right after a Polish letter: `…` stands directly after it.
    assert any(text[-2] in "ąćęłńóśźż" for text in truncated)
    assert len(active["mail"]["data"]["messages"]) == 20
    for name, state in active.items():
        for value in state["data"].values():
            if isinstance(value, list):
                assert 3 <= len(value) <= 20, name
    assert active["calendar"]["data"]["events"][0]["organizer"] is None
    assert active["media"]["data"]["album"] is None
    assert any(m["last_run"] is None for m in active["macros"]["data"]["macros"])
    assert any(m["unread"] == 0 for m in active["mail"]["data"]["accounts"])
    assert active["claude_usage"]["data"]["session_5h"]["used_pct"] == 100


def test_no_real_user_data() -> None:
    for path in FILES:
        text = path.read_text(encoding="utf-8")
        lowered = text.lower()
        for forbidden in ("@gmail",):
            assert forbidden not in lowered, (path.name, forbidden)
        for address in re.findall(r"[\w.+-]+@[\w.-]+", text):
            assert address.endswith("@example.invalid"), (path.name, address)


def test_standup_text_comes_from_real_formatter() -> None:
    result = load("action_result_standup.json")["result"]
    text = standup_text(
        since=datetime.fromisoformat(result["since"]),
        from_status="W toku",
        to_status="Code review",
        done=[StandupIssue.model_validate(item) for item in result["done"]],
        in_progress=[StandupIssue.model_validate(item) for item in result["in_progress"]],
        pushes=[StandupPush.model_validate(item) for item in result["pushes"]],
        warnings=result["warnings"],
    )
    assert result["text"] == text
    assert all(StandupCommit.model_validate(c) for p in result["pushes"] for c in p["commits"])


def test_no_timestamp_is_after_the_sample_clock() -> None:
    # Times from the future (except limits' `resets_at`, the `calendar` plan, `weather` forecast)
    # would show that the sample does not match the 09:41 clock.
    now = datetime.fromtimestamp(EPOCH).astimezone()

    def timestamps(value: Any, key: str = "") -> list[tuple[str, str]]:
        found: list[tuple[str, str]] = []
        if isinstance(value, dict):
            for name, item in value.items():
                if name in {"calendar", "weather"}:
                    continue
                found += timestamps(item, name)
        elif isinstance(value, list):
            for item in value:
                found += timestamps(item, key)
        elif isinstance(value, str) and (key.endswith("_at") or key == "since"):
            if key != "resets_at":
                found.append((key, value))
        return found

    names = ["snapshot_active.json", "snapshot_locked.json", "topic_mail_stale.json"]
    names += [p.name for p in FILES if p.name.startswith("topic_")]
    checked = 0
    for name in names:
        for key, value in timestamps(load(name)):
            assert datetime.fromisoformat(value) <= now, (name, key, value)
            checked += 1
    assert checked > 50


def test_counters_are_distinguishable_and_consistent() -> None:
    topics = load("snapshot_active.json")["topics"]
    jira = topics["jira"]["data"]
    assert sum(jira["counts"].values()) > len(jira["issues"])
    mail = topics["mail"]["data"]
    assert mail["unread_total"] > len(mail["messages"])
    assert mail["unread_total"] == sum(a["unread"] for a in mail["accounts"])
    chat = topics["chat"]["data"]
    assert chat["unread_total"] == sum(space["unread"] for space in chat["spaces"])
    locked = load("snapshot_locked.json")["topics"]
    assert locked["jira"]["data"] == {"count": sum(jira["counts"].values())}
    assert locked["mail"]["data"] == {"count": mail["unread_total"]}
    # The display takes `discord.unread` (counter from LauncherEntry), not the sum of rows.
    discord = topics["discord"]["data"]
    assert discord["unread"] > sum(c["unread"] for c in discord["conversations"])
    assert locked["discord"]["data"] == {"count": 5}


def test_extension_health_matches_topics() -> None:
    topics = load("snapshot_active.json")["topics"]
    extensions = topics["health"]["data"]["extensions"]
    assert topics["mail"]["status"] == "ok"
    assert extensions["thunderbird"]["connected"] is True
    assert extensions["chrome"]["connected"] is True


def test_macros_sample_has_look_and_favorites() -> None:
    data = load("topic_macros_ok.json")["state"]["data"]
    assert data["favorites"] == ["startup", "lock", "standup"]
    assert [(m["id"], m["label"], m["icon"], m["color"], m["running"]) for m in data["macros"]] == [
        ("startup", "Startup", "rocket_launch", "orange", False),
        ("lock", "Zablokuj", "lock", None, False),
        ("standup", "Podsumowanie wczoraj", "record_voice_over", "purple", False),
        ("focus", "Skupienie", None, None, True),
        ("jira", "Jira", "confirmation_number", "blue", False),
        ("docs", "Dokumentacja projektu i notatki zespołu", "description", "green", False),
        ("branch.open_ticket", "Ticket z gałęzi", "confirmation_number", "blue", False),
    ]
    for macro in data["macros"]:
        assert macro["icon"] in (None, *MACRO_ICONS)
        assert macro["color"] in (None, *MACRO_COLORS)


def test_system_sample_histories() -> None:
    state = load("topic_system_ok.json")["state"]
    assert state["updated_at"] == "2026-10-06T09:40:30+02:00"
    data = state["data"]
    topic_data(TOPIC_MODELS["system"], data)
    pairs = [
        (data["cpu"]["history"], data["cpu"]["pct"]),
        (data["memory"]["history"], data["memory"]["pct"]),
        (data["temperature"]["history"], data["temperature"]["celsius"]),
        (data["network"]["down_history"], data["network"]["down_bytes_per_s"]),
        (data["network"]["up_history"], data["network"]["up_bytes_per_s"]),
    ]
    for history, current in pairs:
        assert len(history) == 60
        assert history[-1] == current
    assert data["disk"]["path"] == "/"
    assert len(data["processes"]["top_cpu"]) == len(data["processes"]["top_memory"]) == 3
    health = load("snapshot_active.json")["topics"]["health"]["data"]["sources"]["system"]
    assert health == {"status": "ok", "last_ok_at": state["updated_at"], "error": None}


def test_discord_redacted_sample_matches_privacy_gate() -> None:
    full = load("topic_discord_ok.json")
    redacted = load("topic_discord_redacted.json")
    assert {key: redacted[key] for key in ("v", "type", "name")} == {
        "v": 1,
        "type": "topic",
        "name": "discord",
    }
    state = TopicState.model_validate(full["state"])
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_topic(
        "discord", state, active=False
    )
    assert redacted["state"] == projected.model_dump(mode="json")
    assert redacted["state"]["data"] == {"count": 5}


def everything(_topic: str) -> bool:
    return True


def test_layout_sample_is_resolved_default() -> None:
    """`topic_layout_ok.json` is the default layout of a daemon with every module on."""
    message = load("topic_layout_ok.json")
    assert (message["name"], message["state"]["status"]) == ("layout", "ok")
    expected = resolve(None, full_catalog(), everything, everything)
    assert message["state"]["data"] == expected.model_dump(mode="json")
    # What the display subscribes to: every topic but the four it always has.
    assert set(message["state"]["data"]["topics"]) <= set(load("hello.json")["topics"])
    assert not {"session", "clock", "health", "layout"} & set(message["state"]["data"]["topics"])


def test_layout_unavailable_sample_has_each_reason() -> None:
    """One widget per reason: an unknown type, and a type whose module is off (no `jira`); the
    carousel is not the default one."""
    message = load("topic_layout_unavailable.json")
    assert (message["name"], message["state"]["status"]) == ("layout", "ok")
    data = message["state"]["data"]
    topic_data(TOPIC_MODELS["layout"], data)
    widgets = [widget for screen in data["screens"] for widget in screen["widgets"]]
    assert {w["reason"] for w in widgets if not w["available"]} == {"unknown_type", "module_off"}
    assert all((w["reason"] is None) == w["available"] for w in widgets)
    config = LayoutConfig.model_construct(
        bar=["jira", "bitbucket"],
        screens=[
            ScreenConfig.model_construct(
                name="Praca",
                icon="confirmation_number",
                color="blue",
                widgets=[
                    WidgetConfig.model_construct(type=type_, at=at, size=(2, 4), options={})
                    for type_, at in (("jira", (0, 0)), ("bitbucket", (2, 0)), ("hologram", (4, 0)))
                ],
            )
        ],
    )

    def jira_off(topic: str) -> bool:
        return topic != "jira"

    expected = resolve(config, full_catalog(), jira_off, everything)
    # The carousel of a config that turns auto-advance off and sets 30 s.
    carousel = LayoutCarousel(auto_advance=False, interval_s=30)
    assert LayoutData.model_validate(data) == expected.model_copy(update={"carousel": carousel})
    # A bar entry whose topics are all off is dropped, so is a missing macros button.
    assert [entry["kind"] for entry in data["bar"]] == ["bitbucket"]
    assert data["macros_screen"] is None
    assert "jira" not in data["topics"]


def test_view_list_and_counter_samples() -> None:
    """The list and counter views have no built-in source: checked against the shapes."""
    listing = load("topic_view_list_ok.json")
    assert (listing["name"], listing["state"]["status"]) == ("view.example.list", "ok")
    topic_data(ListView, listing["state"]["data"])
    items = listing["state"]["data"]["items"]
    assert items and any(item["action"] for item in items)
    assert any(item["action"] is None for item in items)
    assert listing["state"]["data"]["count"] == 3

    counter = load("topic_view_counter_ok.json")
    assert (counter["name"], counter["state"]["status"]) == ("view.example.counter", "ok")
    topic_data(CounterView, counter["state"]["data"])


def test_view_list_locked_sample_matches_privacy_gate() -> None:
    """A `counter` source's list view while locked: only its count (spec §7)."""
    full = load("topic_view_list_ok.json")
    locked = load("topic_view_list_locked.json")
    assert {key: locked[key] for key in ("v", "type", "name")} == {
        "v": 1,
        "type": "topic",
        "name": full["name"],
    }
    # The template module declares a `list` view on a counter topic; the gate treats its view
    # like any other topic of the catalog.
    policy = full_catalog((*BUILTIN_MODULES, TEMPLATE_MODULE)).privacy()
    projected = PrivacyGate(show_counts=True, policy=policy).project_topic(
        full["name"], TopicState.model_validate(full["state"]), active=False
    )
    assert locked["state"] == projected.model_dump(mode="json")
    assert locked["state"]["status"] == "redacted"
    assert locked["state"]["data"] == {"count": 3}


def test_view_topics_of_samples_are_declared_views() -> None:
    """The weather view is a built-in topic, the example's list a template module's."""
    assert "view.weather.value" in TOPIC_MODELS
    template = full_catalog((*BUILTIN_MODULES, TEMPLATE_MODULE)).topics
    assert template["view.example.list"].model is ListView
