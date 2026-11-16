"""`GET /api/v1/settings/layout`: the layout editor's catalog (layout editor plan, "Editor payload")."""

import json
from pathlib import Path
from typing import Any, Literal, get_args

import pytest
from pydantic import BaseModel

from tests.settings.conftest import Api, OpenApi
from tests.settings.test_access import AUTH
from tests.test_app import WEATHER
from zerknij.app import Daemon
from zerknij.catalog import TopicCatalog, full_catalog
from zerknij.core.model import Strict
from zerknij.core.modules import TopicSpec, WidgetSpec, fixed_topics
from zerknij.core.topics import TopicStatus
from zerknij.core.views import CounterView
from zerknij.layout.config import BAR_COUNTERS, LayoutConfig, layout_to_raw
from zerknij.layout.core_widgets import CORE_WIDGETS
from zerknij.layout.defaults import default_layout
from zerknij.modules import BUILTIN_MODULES
from zerknij.settings.api import LAYOUT_PATH
from zerknij.settings.layout_editor import (
    EditorWidget,
    LayoutEditorPayload,
    TypedBarCounter,
    editor_payload,
)

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24

PROTOCOL = Path(__file__).parents[2] / "protocol"
FIXTURE = Path(__file__).parents[1] / "settings_ui" / "fixtures" / "layout_editor.json"

LAYOUT = {
    "bar": [],
    "screens": [
        {
            "name": "Moje",
            "icon": "bolt",
            "widgets": [{"type": "weather_now", "at": [0, 0], "size": [3, 2]}],
        }
    ],
}


async def payload_of(open_api: OpenApi, **kwargs: Any) -> tuple[Api, dict[str, Any]]:
    """A daemon with weather and the default modules on (`make_daemon`), and its payload."""
    api = await open_api(weather=WEATHER, **kwargs)
    return api, await api.json(LAYOUT_PATH)


def widget(payload: dict[str, Any], type_: str) -> dict[str, Any]:
    found: dict[str, Any] = next(w for w in payload["widgets"] if w["type"] == type_)
    return found


def enabled_in(daemon: Daemon) -> Any:
    def enabled(topic: str) -> bool:
        state = daemon.store.get(topic)
        return state is not None and state.status != TopicStatus.DISABLED

    return enabled


async def test_payload_default_without_key(open_api: OpenApi) -> None:
    """The default is the composed one, also while the config has its own `layout` key (the
    key itself the panel reads from `/config`)."""
    for layout in (None, LAYOUT):
        api, payload = await payload_of(open_api, layout=layout)
        assert set(payload) == {"default", "grid", "limits", "widgets", "bar"}
        daemon = api.daemon
        expected = layout_to_raw(default_layout(daemon.catalog, enabled_in(daemon)))
        assert payload["default"] == json.loads(json.dumps(expected))
        names = [screen["name"] for screen in payload["default"]["screens"]]
        # Google, mail and the Atlassian modules are off: no "Praca" screen.
        assert names == ["Start", "Komunikacja", "Agenci", "Komputer", "Muzyka", "Makra"]
        assert payload["grid"] == {"columns": 6, "rows": 4}
        assert payload["limits"] == {"screens": 8, "bar": 6, "name": 24}


async def test_payload_widget_order(open_api: OpenApi) -> None:
    """By the first default placement (screen, then order), then the widgets without one, then
    the generic ones."""
    _, payload = await payload_of(open_api)
    assert [w["type"] for w in payload["widgets"]] == [
        "meeting_next",
        "meetings_today",
        "weather_now",
        "mail",
        "chats",
        "messenger",
        "jira",
        "bitbucket",
        "tasks",
        "agent_usage",
        "agent_sessions",
        "cpu",
        "memory",
        "temperature",
        "network",
        "disk",
        "processes",
        "player",
        "mic",
        "macros",
        "weather_hours",
        "list",
        "value",
        "counter",
    ]


async def test_payload_sizes_match_catalog(open_api: OpenApi) -> None:
    _, payload = await payload_of(open_api)
    sizes = json.loads((PROTOCOL / "widget_sizes.json").read_text(encoding="utf-8"))
    catalog = full_catalog().widgets
    assert len(payload["widgets"]) == len(catalog) == len(sizes)
    for entry in payload["widgets"]:
        spec = catalog[entry["type"]]
        assert (entry["min"], entry["max"]) == (list(spec.min_size), list(spec.max_size))
        assert {"min": entry["min"], "max": entry["max"]} == sizes[entry["type"]]
        assert entry["icon"] == spec.icon


async def test_payload_off_module_widget(open_api: OpenApi) -> None:
    _, payload = await payload_of(open_api)
    meeting = widget(payload, "meeting_next")
    assert meeting == {
        "type": "meeting_next",
        "module": "google",
        "text_key": "google.widget.meeting_next",
        "icon": "event",
        "min": [3, 2],
        "max": [6, 2],
        "available": False,
        "options": [],
    }
    # A core widget whose modules (google's `chat`, discord) are all off.
    chats = widget(payload, "chats")
    assert (chats["module"], chats["text_key"], chats["available"]) == (
        None,
        "panel.layout.widget.chats",
        False,
    )
    weather = widget(payload, "weather_now")
    assert (weather["module"], weather["available"]) == ("weather", True)
    # A widget without a default placement is listed too.
    assert widget(payload, "weather_hours")["available"] is True


async def test_payload_generic_topics(open_api: OpenApi) -> None:
    _, payload = await payload_of(open_api)
    value = widget(payload, "value")
    assert value["available"] is True
    assert value["options"] == [
        {
            "name": "topic",
            "text_key": "panel.layout.option.topic",
            "values": [{"value": "weather", "text_key": None, "available": True}],
            "default": None,
        }
    ]
    for type_ in ("list", "counter"):
        entry = widget(payload, type_)
        assert entry["available"] is False, type_
        assert entry["options"][0]["values"] == [], type_
        assert entry["options"][0]["default"] is None, type_


async def test_payload_agent_option_availability(open_api: OpenApi) -> None:
    """Claude is on in `make_daemon`, Codex is off."""
    _, payload = await payload_of(open_api)
    for type_ in ("agent_usage", "agent_sessions"):
        entry = widget(payload, type_)
        assert entry["available"] is True, type_  # with the first value, claude
        assert entry["options"] == [
            {
                "name": "agent",
                "text_key": "panel.layout.option.agent",
                "values": [
                    {"value": "claude", "text_key": "panel.layout.value.claude", "available": True},
                    {"value": "codex", "text_key": "panel.layout.value.codex", "available": False},
                ],
                "default": "claude",
            }
        ], type_
    messenger = widget(payload, "messenger")
    assert messenger["available"] is True
    assert messenger["options"][0]["default"] == "messenger"
    assert [v["available"] for v in messenger["options"][0]["values"]] == [True, True]


async def test_payload_bar_entries(open_api: OpenApi) -> None:
    _, payload = await payload_of(open_api)
    # The browser's `messengers` is on; mail, google's `chat`, discord and Atlassian are off. No
    # built-in module has a counter view.
    assert payload["bar"] == [
        {"entry": "mail", "text_key": "panel.layout.bar.mail", "available": False},
        {"entry": "chats", "text_key": "panel.layout.bar.chats", "available": False},
        {"entry": "messengers", "text_key": "panel.layout.bar.messengers", "available": True},
        {"entry": "jira", "text_key": "panel.layout.bar.jira", "available": False},
        {"entry": "bitbucket", "text_key": "panel.layout.bar.bitbucket", "available": False},
    ]


class _Tally(BaseModel):
    count: int


def _tally_counter(data: _Tally) -> CounterView:
    return CounterView(count=data.count, label="Tally")


def test_payload_bar_counter_entries() -> None:
    """A module counter view stands in the bar after the typed counters, on when its view is."""
    catalog = TopicCatalog.build(
        (
            TopicSpec("tally", _Tally, views={"counter": _tally_counter}),
            TopicSpec("idle", _Tally, views={"counter": _tally_counter}),
            TopicSpec("ghost", _Tally, views={"counter": _tally_counter}),
        ),
        CORE_WIDGETS,
    )
    states = {
        "messengers": TopicStatus.OK,
        "view.tally.counter": TopicStatus.OK,
        "view.idle.counter": TopicStatus.DISABLED,
    }  # `view.ghost.counter` is not registered
    payload = editor_payload(catalog, (), states.get)
    bar = payload.model_dump(mode="json")["bar"]
    assert [entry["entry"] for entry in bar[:5]] == [
        "mail",
        "chats",
        "messengers",
        "jira",
        "bitbucket",
    ]
    assert [entry["available"] for entry in bar[:5]] == [False, False, True, False, False]
    assert bar[5:] == [
        {"entry": {"counter": "tally"}, "text_key": "panel.layout.bar.counter", "available": True},
        {"entry": {"counter": "idle"}, "text_key": "panel.layout.bar.counter", "available": False},
    ]
    counter = next(w for w in payload.widgets if w.type == "counter")
    assert [(v.value, v.available) for v in counter.options[0].values] == [
        ("tally", True),
        ("idle", False),
    ]
    assert counter.available is True  # with its first topic


async def test_payload_requires_panel_session(open_api: OpenApi) -> None:
    api = await open_api(weather=WEATHER)
    panel = api.panel
    assert (await panel.request("GET", LAYOUT_PATH)).status == 401
    assert (await panel.request("GET", LAYOUT_PATH, headers=AUTH)).status == 401
    # The cookie alone, without the tab's session header.
    assert (await panel.request("GET", LAYOUT_PATH, cookie=api.cookie)).status == 401
    assert (await api.get(LAYOUT_PATH)).status == 200


def test_js_fixture_matches_model() -> None:
    """The panel's test fixture is a payload the daemon's model accepts, unchanged, whose widget
    catalog is the built-in one (its availability and topic values are synthetic)."""
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload = LayoutEditorPayload.model_validate(raw)
    assert payload.model_dump(mode="json") == raw
    LayoutConfig.model_validate(raw["default"])
    built = editor_payload(full_catalog(), BUILTIN_MODULES, lambda topic: TopicStatus.OK)

    def shape(widgets: list[EditorWidget]) -> list[tuple[Any, ...]]:
        return [
            (w.type, w.module, w.text_key, w.icon, w.min, w.max, [o.name for o in w.options])
            for w in widgets
        ]

    assert shape(payload.widgets) == shape(built.widgets)


def test_typed_bar_counters_match_the_config() -> None:
    assert get_args(TypedBarCounter) == BAR_COUNTERS


class _ModeOptions(Strict):
    mode: Literal["a", "b", "c"] = "b"


class _PlainOptions(Strict):
    mode: Literal["a", "b"]


def test_option_default_is_the_models_own() -> None:
    """An option's `default` is its field's default when set, else its first value."""
    catalog = TopicCatalog.build(
        (
            TopicSpec("tally", _Tally),
            WidgetSpec("with_default", fixed_topics("tally"), (1, 1), (2, 2), _ModeOptions),
            WidgetSpec("without", fixed_topics("tally"), (1, 1), (2, 2), _PlainOptions),
        )
    )
    payload = editor_payload(catalog, (), {"tally": TopicStatus.OK}.get)
    defaults = {w.type: w.options[0].default for w in payload.widgets}
    assert defaults == {"with_default": "b", "without": "a"}
