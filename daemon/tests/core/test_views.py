"""Topic views for the generic widgets (layouts spec §6, plan task D5)."""

import dataclasses
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel
from structlog.testing import capture_logs

from tests.helpers.clock import FakeClock
from zerknij.catalog import TopicCatalog, full_catalog
from zerknij.core.actions import ActionRegistry, NoParams
from zerknij.core.db import Database
from zerknij.core.modules import LockPolicy, TopicSpec
from zerknij.core.privacy import PrivacyGate
from zerknij.core.store import NOT_YET_READ, StateStore
from zerknij.core.topics import ErrorKind, TopicState, TopicStatus
from zerknij.core.views import (
    CounterView,
    ListItem,
    ListView,
    ValueView,
    ViewAction,
    ViewPublisher,
    ViewShape,
    view_topic,
)
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE
from zerknij.modules._template.source import ExampleData, ExampleItem
from zerknij.modules.weather import MODULE as WEATHER_MODULE
from zerknij.modules.weather.source import WeatherData, WeatherToday

SECRET = "SEKRET-WIDOK-40005"
SHAPES: tuple[ViewShape, ...] = ("list", "value", "counter")


class Things(BaseModel):
    total: int
    titles: list[str]


def things_count(data: dict[str, Any]) -> int:
    count: int = data["total"]
    return count


def things_list(model: Things) -> ListView:
    return ListView(
        header="Rzeczy",
        items=[
            ListItem(title=title, action=ViewAction(name="demo.open", params={"i": index}))
            for index, title in enumerate(model.titles)
        ],
    )


def things_value(model: Things) -> ValueView:
    return ValueView(label="Pierwsza", value=model.titles[0] if model.titles else "-")


def things_counter(model: Things) -> CounterView:
    # Deliberately not the source's count: a counter source's views carry the source's count.
    return CounterView(count=len(model.titles), label="Rzeczy")


VIEWS: dict[ViewShape, Any] = {
    "list": things_list,
    "value": things_value,
    "counter": things_counter,
}


def things_spec(
    lock: LockPolicy = "hidden", views: dict[ViewShape, Any] | None = None, name: str = "things"
) -> TopicSpec:
    return TopicSpec(
        name,
        Things,
        lock=lock,
        count=things_count if lock == "counter" else None,
        views=VIEWS if views is None else views,
    )


def things(*titles: str, total: int | None = None) -> Things:
    return Things(total=len(titles) if total is None else total, titles=list(titles))


@dataclass
class Rig:
    clock: FakeClock
    store: StateStore
    catalog: TopicCatalog
    registry: ActionRegistry
    publisher: ViewPublisher

    def view(self, shape: ViewShape, topic: str = "things") -> TopicState:
        state = self.store.get(view_topic(topic, shape))
        assert state is not None
        return state

    def source(self, topic: str = "things") -> TopicState:
        state = self.store.get(topic)
        assert state is not None
        return state


async def _noop(_params: BaseModel) -> dict[str, Any]:
    return {}


def make_rig(
    *specs: TopicSpec,
    disabled: dict[str, str] | None = None,
    db: Database | None = None,
    actions: tuple[str, ...] = ("demo.open",),
) -> Rig:
    clock = FakeClock()
    store = StateStore(db if db is not None else Database(None), clock)
    catalog = TopicCatalog.build(specs or (things_spec(),))
    for spec in catalog.topics.values():
        if not spec.name.startswith("view."):
            reason = (disabled or {}).get(spec.name)
            store.register(spec.name, disabled_reason=reason, volatile=spec.volatile)
    registry = ActionRegistry()
    for name in actions:
        registry.register(name, NoParams, _noop)
    publisher = ViewPublisher(store, catalog, registry, clock=clock)
    return Rig(clock, store, catalog, registry, publisher)


def expected_list(*titles: str, count: int | None = None) -> dict[str, Any]:
    return {
        "header": "Rzeczy",
        "items": [
            {
                "title": title,
                "subtitle": None,
                "icon": None,
                "badge": None,
                "action": {"name": "demo.open", "params": {"i": index}},
            }
            for index, title in enumerate(titles)
        ],
        "count": count,
    }


def test_view_follows_source_states() -> None:
    rig = make_rig()
    subscription = rig.store.subscribe()
    # Registered after the source, in shape order, volatile, mirroring "not read yet".
    assert rig.store.names() == ["things", *(view_topic("things", s) for s in SHAPES)]
    for shape in SHAPES:
        assert rig.store.is_volatile(view_topic("things", shape))
        state = rig.view(shape)
        assert state.status == TopicStatus.ERROR
        assert state.error == rig.source().error
        assert state.error is not None and state.error.message == NOT_YET_READ
        assert state.data is None

    # A source flapping between ok and error: the views are in step after every change, and the
    # change reaches subscribers in the same batch as the source's.
    for round_ in range(3):
        rig.clock.advance(60)
        rig.store.publish("things", things(f"a{round_}", "b"))
        source = rig.source()
        assert rig.view("list").model_dump() == {
            "status": TopicStatus.OK,
            "updated_at": source.updated_at,
            "error": None,
            "data": expected_list(f"a{round_}", "b"),
        }
        assert rig.view("value").data == {
            "label": "Pierwsza",
            "value": f"a{round_}",
            "detail": None,
            "count": None,
        }
        assert rig.view("counter").data == {"count": 2, "label": "Rzeczy"}
        batch = subscription._pending
        assert {"things", *(view_topic("things", s) for s in SHAPES)} <= set(batch)
        subscription._pending = {}

        rig.clock.advance(60)
        rig.store.fail("things", ErrorKind.NETWORK, "Usługa: HTTP 503")
        source = rig.source()
        assert source.status == TopicStatus.STALE
        for shape in SHAPES:
            view = rig.view(shape)
            assert view.status == TopicStatus.STALE
            assert view.error == source.error
            assert view.updated_at == source.updated_at
        assert rig.view("list").data == expected_list(f"a{round_}", "b")
        assert set(subscription._pending) == {"things", *(view_topic("things", s) for s in SHAPES)}
        subscription._pending = {}

    # A topic in `error` (no data): the views are `error` with the source's error.
    rig2 = make_rig()
    rig2.store.fail("things", ErrorKind.AUTH, "Usługa: HTTP 401")
    for shape in SHAPES:
        view = rig2.view(shape)
        assert view.status == TopicStatus.ERROR
        assert view.error == rig2.source().error
        assert view.data is None


def test_view_mirrors_silent_republish_without_notifying() -> None:
    rig = make_rig()
    rig.store.publish("things", things("a"))
    subscription = rig.store.subscribe()
    rig.clock.advance(30)
    rig.store.publish("things", things("a"))  # same data: the store notifies nobody
    assert subscription._pending == {}
    for shape in SHAPES:
        assert rig.view(shape).updated_at == rig.source().updated_at == rig.clock.now()


def test_view_of_disabled_source_is_disabled() -> None:
    reason = "Brak sekcji things w config.yaml"
    rig = make_rig(disabled={"things": reason})
    for shape in SHAPES:
        view = rig.view(shape)
        assert view.status == TopicStatus.DISABLED
        assert view.error == rig.source().error
        assert view.error is not None
        assert view.error.kind == ErrorKind.CONFIG
        assert view.error.message == reason


def test_raising_view_is_error_without_text() -> None:
    def broken(_model: Things) -> ListView:
        raise RuntimeError(SECRET)

    rig = make_rig(
        things_spec(views={"list": broken, "value": things_value}),
        TopicSpec("other", Things, views={"value": things_value}),
    )
    with capture_logs() as logs:
        rig.store.publish("things", things(SECRET))
        rig.store.publish("other", things("x"))
    view = rig.view("list")
    assert view.status == TopicStatus.ERROR
    assert view.data is None
    assert view.error is not None
    assert view.error.kind == ErrorKind.INTERNAL
    assert view.error.message == "Widok: RuntimeError"
    # The other view of the same topic and other topics go on.
    assert rig.view("value").status == TopicStatus.OK
    assert rig.source().status == TopicStatus.OK
    assert rig.view("value", "other").status == TopicStatus.OK
    assert SECRET not in repr(logs)
    assert {"event": "view_failed", "topic": "view.things.list", "error": "RuntimeError"} in [
        {key: entry[key] for key in ("event", "topic", "error") if key in entry} for entry in logs
    ]
    # The error streak keeps its `since`; the source's next change recomputes it.
    since = view.error.since
    rig.clock.advance(60)
    rig.store.publish("things", things(SECRET, "b"))
    again = rig.view("list")
    assert again.error is not None and again.error.since == since


def _wrong_type(_model: Things) -> BaseModel:
    return ValueView(label="x", value="y")


def _long_title(_model: Things) -> ListView:
    item = ListItem.model_construct(
        title="x" * 97, subtitle=None, icon=None, badge=None, action=None
    )
    return ListView.model_construct(header="h", items=[item], count=None)


def _too_many_items(_model: Things) -> ListView:
    items = [ListItem(title=str(index)) for index in range(21)]
    return ListView.model_construct(header="h", items=items, count=None)


def _big_params(_model: Things) -> ListView:
    action = ViewAction.model_construct(name="demo.open", params={"id": "x" * 130})
    item = ListItem.model_construct(title="t", subtitle=None, icon=None, badge=None, action=action)
    return ListView.model_construct(header="h", items=[item], count=None)


def _not_a_model(_model: Things) -> Any:
    return {"header": "h", "items": []}


@pytest.mark.parametrize(
    ("view", "error"),
    [
        (_wrong_type, "TypeError"),
        (_not_a_model, "TypeError"),
        (_long_title, "ValidationError"),
        (_too_many_items, "ValidationError"),
        (_big_params, "ValidationError"),
    ],
)
def test_invalid_view_result_is_error(view: Any, error: str) -> None:
    rig = make_rig(things_spec(views={"list": view}))
    rig.store.publish("things", things("a"))
    state = rig.view("list")
    assert state.status == TopicStatus.ERROR
    assert state.data is None
    assert state.error is not None
    assert state.error.kind == ErrorKind.INTERNAL
    assert state.error.message == f"Widok: {error}"


def test_invalid_stale_source_data_is_view_error(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    db.save_topic("things", {"total": "many"}, FakeClock().now())  # a row of an older model
    rig = make_rig(db=db)
    rig.store.restore()
    assert rig.source().status == TopicStatus.STALE
    state = rig.view("list")
    assert state.status == TopicStatus.ERROR
    assert state.error is not None and state.error.message == "Widok: ValidationError"
    db.close()


def test_view_texts_and_params_limits() -> None:
    ListItem(title="t" * 96, subtitle="s" * 96, icon="i" * 32, badge="b" * 16)
    ListView(header="h" * 48, items=[ListItem(title="t")] * 20)
    ValueView(label="l" * 96, value="v" * 96, detail="d" * 96)
    CounterView(count=0, label="l" * 96)
    ViewAction(name="a", params={"id": "x" * 119})  # {"id":"x…"} is 128 bytes
    for build in (
        lambda: ListItem(title="t" * 97),
        lambda: ListItem(title="t", subtitle="s" * 97),
        lambda: ListItem(title="t", badge="b" * 17),
        lambda: ListItem(title="t", icon="i" * 33),
        lambda: ListView(header="h" * 49, items=[]),
        lambda: ListView(header="h", items=[ListItem(title="t")] * 21),
        lambda: ValueView(label="l" * 97, value="v"),
        lambda: ValueView(label="l", value="v" * 97),
        lambda: ValueView(label="l", value="v", detail="d" * 97),
        lambda: CounterView(count=-1, label="l"),
        lambda: ViewAction(name="a", params={"id": "x" * 120}),
        lambda: ViewAction(name="a", params={"id": "ż" * 60}),  # 2 bytes each in UTF-8
    ):
        with pytest.raises(ValueError):
            build()


def test_unknown_action_dropped() -> None:
    def mixed(_model: Things) -> ListView:
        return ListView(
            header="h",
            items=[
                ListItem(title="known", action=ViewAction(name="demo.open")),
                ListItem(title="unknown", action=ViewAction(name=f"{SECRET}.open")),
            ],
        )

    rig = make_rig(things_spec(views={"list": mixed}))
    with capture_logs() as logs:
        rig.store.publish("things", things("a"))
        rig.clock.advance(60)
        rig.store.publish("things", things("a"))  # the same data read again: logged once
    data = rig.view("list").data
    assert data is not None
    assert [item["action"] for item in data["items"]] == [
        {"name": "demo.open", "params": {}},
        None,
    ]
    assert data["items"][1]["title"] == "unknown"
    unknown = [entry for entry in logs if entry["event"] == "view_action_unknown"]
    assert unknown == [
        {"event": "view_action_unknown", "topic": "view.things.list", "log_level": "warning"}
    ]
    assert SECRET not in repr(logs)


def test_counter_source_views_carry_count() -> None:
    rig = make_rig(things_spec(lock="counter"))
    rig.store.publish("things", things("a", "b", total=27))
    list_data = rig.view("list").data
    value_data = rig.view("value").data
    counter_data = rig.view("counter").data
    assert list_data is not None and list_data["count"] == 27
    assert value_data is not None and value_data["count"] == 27
    assert counter_data == {"count": 27, "label": "Rzeczy"}  # the source's count, not the view's
    gate = PrivacyGate(show_counts=True, policy=rig.catalog.privacy())
    for shape in SHAPES:
        projected = gate.project_topic(view_topic("things", shape), rig.view(shape), active=False)
        assert projected.data == {"count": 27}


def test_counter_source_with_invalid_count_fails_closed() -> None:
    rig = make_rig(things_spec(lock="counter"))
    rig.store.publish("things", things("a", total=-1))
    list_data = rig.view("list").data
    assert list_data is not None and list_data["count"] is None
    value_data = rig.view("value").data
    assert value_data is not None and value_data["count"] is None
    counter = rig.view("counter")
    assert counter.status == TopicStatus.ERROR
    assert counter.error is not None and counter.error.message == "Widok: ValidationError"
    gate = PrivacyGate(show_counts=True, policy=rig.catalog.privacy())
    for shape in SHAPES:
        projected = gate.project_topic(view_topic("things", shape), rig.view(shape), active=False)
        assert projected.status == TopicStatus.REDACTED
        assert projected.data is None


def test_views_volatile(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    rig = make_rig(db=db)
    rig.store.publish("things", things("a"))
    assert set(db.load_topics()) == {"things"}
    published = rig.view("list").data

    # After a restart the source comes back `stale` and its views are computed from it once.
    rig2 = make_rig(db=db)
    for shape in SHAPES:
        assert rig2.view(shape).status == TopicStatus.ERROR
    rig2.store.restore()
    for shape in SHAPES:
        view = rig2.view(shape)
        assert view.status == TopicStatus.STALE
        assert view.error == rig2.source().error
    assert rig2.view("list").data == published
    assert set(db.load_topics()) == {"things"}
    db.close()


@pytest.mark.parametrize("lock", ["hidden", "visible", "counter"])
@pytest.mark.parametrize("shape", SHAPES)
def test_view_locked_projection(lock: LockPolicy, shape: ViewShape) -> None:
    rig = make_rig(things_spec(lock=lock))
    rig.store.publish("things", things(SECRET, SECRET, total=5))
    name = view_topic("things", shape)
    state = rig.view(shape)
    assert state.status == TopicStatus.OK
    for show_counts in (True, False):
        gate = PrivacyGate(show_counts=show_counts, policy=rig.catalog.privacy())
        assert gate.project_topic(name, state, active=True) is state
        projected = gate.project_topic(name, state, active=False)
        if lock == "visible":
            assert projected is state
            continue
        assert projected.status == TopicStatus.REDACTED
        assert projected.error is None
        assert SECRET not in projected.model_dump_json()
        if lock == "counter" and show_counts:
            assert projected.data == {"count": 5}
        else:
            assert projected.data is None
    # While locked, a view shows what its source shows.
    gate = PrivacyGate(show_counts=True, policy=rig.catalog.privacy())
    source = gate.project_topic("things", rig.source(), active=False)
    view = gate.project_topic(name, state, active=False)
    assert view.status == source.status
    if lock != "visible":
        assert view.data == source.data


def weather(temp_c: float) -> WeatherData:
    return WeatherData(
        temp_c=temp_c,
        apparent_c=temp_c - 2,
        weather_code=3,
        description="pochmurno",
        is_day=True,
        wind_kmh=10.0,
        today=WeatherToday(
            min_c=5.0, max_c=15.0, precip_prob_pct=None, sunrise="06:40", sunset="16:30"
        ),
        hours=[],
    )


@pytest.mark.parametrize(
    ("temp_c", "shown"),
    [
        (13.2, "13°"),
        (12.6, "13°"),
        (-0.4, "0°"),
        (-3.6, "-4°"),
        (0.0, "0°"),
        # Halves away from zero, as the display's bar (`round_temp` in `display/src/ui/ds_bar.c`).
        (12.5, "13°"),
        (-2.5, "-3°"),
        (0.5, "1°"),
    ],
)
def test_weather_value_view(temp_c: float, shown: str) -> None:
    (topic,) = WEATHER_MODULE.topics
    assert set(topic.views) == {"value"}
    view = topic.views["value"](weather(temp_c))
    assert view == ValueView(label="Pogoda", value=shown, detail="pochmurno")


def test_template_list_view() -> None:
    (topic,) = TEMPLATE_MODULE.topics
    assert set(topic.views) == {"list"}
    items = [
        ExampleItem(id=f"item-{n}", title=f"Element {n}", url=f"https://example.com/{n}")
        for n in range(25)
    ]
    items[1] = items[1].model_copy(update={"title": "T" * 140})
    view = topic.views["list"](ExampleData(count=27, items=items))
    assert isinstance(view, ListView)
    assert view.header == "Przykład"
    assert len(view.items) == 20
    assert view.items[0] == ListItem(
        title="Element 0", action=ViewAction(name="example.open", params={"id": "item-0"})
    )
    assert len(view.items[1].title) == 96 and view.items[1].title.endswith("…")
    # The publisher puts the source's count in (a counter source).
    assert view.count is None


def test_catalog_declares_view_topics() -> None:
    catalog = full_catalog()
    spec = catalog.topics["view.weather.value"]
    assert spec.model is ValueView
    assert spec.lock == "visible"
    assert spec.count is None
    assert spec.volatile
    assert spec.views == {}
    names = [name for name in catalog.topics if name.startswith("view.")]
    assert names == [
        view_topic(topic.name, shape)
        for module in BUILTIN_MODULES
        for topic in module.topics
        for shape in topic.views
    ]

    template = full_catalog((*BUILTIN_MODULES, TEMPLATE_MODULE))
    view = template.topics["view.example.list"]
    assert view.model is ListView
    assert view.lock == "counter"
    assert view.volatile
    assert template.privacy().counters["view.example.list"]({"count": 4, "items": []}) == 4

    for shape, model in (("list", ListView), ("value", ValueView), ("counter", CounterView)):
        built = TopicCatalog.build([things_spec(lock="counter")])
        assert built.topics[view_topic("things", shape)].model is model

    # A view name colliding with a declared topic is the usual error.
    with pytest.raises(ValueError, match="declared twice"):
        TopicCatalog.build([things_spec(), TopicSpec("view.things.list", Things)])
    with pytest.raises(ValueError, match="declared twice"):
        TopicCatalog.build([TopicSpec("view.things.list", Things), things_spec()])


def test_set_derived_notifies_only_on_change() -> None:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    store.register("view.x.value", volatile=True)
    subscription = store.subscribe()
    state = TopicState(status=TopicStatus.OK, updated_at=clock.now(), data={"a": 1})
    store.set_derived("view.x.value", state)
    assert subscription._pending == {"view.x.value": state}
    subscription._pending = {}
    store.set_derived("view.x.value", state)
    assert subscription._pending == {}
    with pytest.raises(KeyError):
        store.set_derived("view.unknown.value", state)


def test_declared_topic_may_not_use_the_view_prefix() -> None:
    """`health` leaves `view.*` topics out, so a declared topic must not look like a view."""
    with pytest.raises(ValueError, match=r"'view\.' prefix"):
        dataclasses.replace(WEATHER_MODULE, topics=(TopicSpec("view.mine", Things),))
