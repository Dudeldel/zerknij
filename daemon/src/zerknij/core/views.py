"""Topic views for the generic widgets (layouts spec §6).

A module declares, per topic, functions projecting its model into one of three shapes
(`TopicSpec.views`). The catalog derives a topic `view.<topic>.<shape>` from each, with the source's
lock policy (`view_specs`), and `ViewPublisher` keeps every view in step with its source: the same
status, `updated_at` and error, and data computed from the source's data.

Views are volatile: recomputed from their source, never saved and never restored. A view that
fails is `error` with a constant message (`"Widok: <exception class>"`): `health` passes error
messages through unchanged, also while locked, and the exception text may carry topic content.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import structlog
from pydantic import BaseModel, ConfigDict, Field, field_validator

from zerknij.core.actions import ActionRegistry
from zerknij.core.clock import Clock
from zerknij.core.modules import TopicSpec
from zerknij.core.privacy import valid_count
from zerknij.core.store import StateStore
from zerknij.core.topics import ErrorKind, TopicError, TopicState, TopicStatus

if TYPE_CHECKING:
    from zerknij.catalog import TopicCatalog

log = structlog.get_logger(__name__)

ViewShape = Literal["list", "value", "counter"]

VIEW_PREFIX = "view."
TEXT_CHARS = 96  # title, subtitle, label, value, detail
HEADER_CHARS = 48
BADGE_CHARS = 16
ICON_CHARS = 32
MAX_ITEMS = 20
PARAMS_BYTES = 128  # action params as compact UTF-8 JSON
# The ErrorKind of a source that failed unexpectedly (`Supervisor`).
FAILURE_KIND = ErrorKind.INTERNAL


def view_topic(topic: str, shape: ViewShape) -> str:
    return f"{VIEW_PREFIX}{topic}.{shape}"


def is_view_topic(name: str) -> bool:
    """Whether the topic is a derived view (`Module` rejects declared topics with the prefix)."""
    return name.startswith(VIEW_PREFIX)


class ViewAction(BaseModel):
    """An action a tap on a list item runs: a name registered in `ActionRegistry`."""

    model_config = ConfigDict(extra="forbid")

    name: str
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("params")
    @classmethod
    def _params_fit(cls, params: dict[str, Any]) -> dict[str, Any]:
        encoded = json.dumps(params, separators=(",", ":"), ensure_ascii=False).encode()
        if len(encoded) > PARAMS_BYTES:
            raise ValueError(f"params longer than {PARAMS_BYTES} bytes as JSON")
        return params


class ListItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(max_length=TEXT_CHARS)
    subtitle: str | None = Field(default=None, max_length=TEXT_CHARS)
    # A macro icon name (`protocol/macro_icons.json`).
    icon: str | None = Field(default=None, max_length=ICON_CHARS)
    badge: str | None = Field(default=None, max_length=BADGE_CHARS)
    action: ViewAction | None = None


class ListView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    header: str = Field(max_length=HEADER_CHARS)
    items: list[ListItem] = Field(max_length=MAX_ITEMS)
    count: int | None = None  # a counter source's count, set by the publisher


class ValueView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(max_length=TEXT_CHARS)
    value: str = Field(max_length=TEXT_CHARS)
    detail: str | None = Field(default=None, max_length=TEXT_CHARS)
    count: int | None = None  # a counter source's count, set by the publisher


class CounterView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    count: int = Field(ge=0)
    label: str = Field(max_length=TEXT_CHARS)


SHAPE_MODELS: Mapping[ViewShape, type[BaseModel]] = {
    "list": ListView,
    "value": ValueView,
    "counter": CounterView,
}


def view_count(data: dict[str, Any]) -> int:
    """A view's count while locked: the source's count the publisher put in its data."""
    # Unvalidated on purpose: `PrivacyGate` rejects a missing or invalid value (fail-closed).
    count: int = data["count"]
    return count


def view_specs(source: TopicSpec) -> list[TopicSpec]:
    """The derived topics of a source's views, each with the source's lock policy."""
    counter = source.lock == "counter"
    return [
        TopicSpec(
            view_topic(source.name, shape),
            SHAPE_MODELS[shape],
            lock=source.lock,
            count=view_count if counter else None,
            volatile=True,
        )
        for shape in source.views
    ]


@dataclass(frozen=True)
class _View:
    name: str
    shape: ViewShape
    model: type[BaseModel]
    function: Callable[[Any], BaseModel]


@dataclass(frozen=True)
class _Source:
    spec: TopicSpec
    views: tuple[_View, ...]


class ViewPublisher:
    """Registers every declared view of a registered source and keeps it in step with it.

    It listens to the store synchronously (`StateStore.add_listener`): a source's change sets its
    views in the same step, so clients get the source and its views in one batch, and a snapshot
    never pairs a source with a view of other data. `restore` notifies the listener too, so the
    views of restored sources are computed from them once.

    A `counter` source's views carry the source's count (its `count` function on the source data),
    which the gate shows while locked. When that function fails or gives an invalid value, the
    `list` and `value` views keep working with `count: null`, but the `counter` view, whose count
    is required, is `error` (`Widok: ValidationError`) also while unlocked: fail-closed, it never
    falls back to a count of its own.
    """

    def __init__(
        self, store: StateStore, catalog: "TopicCatalog", registry: ActionRegistry, *, clock: Clock
    ) -> None:
        self._store = store
        self._registry = registry
        self._clock = clock
        self._sources: dict[str, _Source] = {}
        for spec in catalog.topics.values():
            state = store.get(spec.name)
            if not spec.views or state is None:
                continue
            views = tuple(
                _View(view_topic(spec.name, shape), shape, SHAPE_MODELS[shape], function)
                for shape, function in spec.views.items()
            )
            disabled = state.status == TopicStatus.DISABLED and state.error is not None
            reason = state.error.message if disabled and state.error is not None else None
            for view in views:
                store.register(view.name, disabled_reason=reason, volatile=True)
            self._sources[spec.name] = _Source(spec, views)
            self._update(self._sources[spec.name], state)
        store.add_listener(self._on_change)

    def _on_change(self, name: str, state: TopicState) -> None:
        # Also called for the views' own changes (`set_derived`): those are not sources.
        source = self._sources.get(name)
        if source is not None:
            self._update(source, state)

    def _update(self, source: _Source, state: TopicState) -> None:
        if state.status not in (TopicStatus.OK, TopicStatus.STALE) or state.data is None:
            mirrored = TopicState(
                status=state.status, updated_at=state.updated_at, error=state.error
            )
            for view in source.views:
                self._store.set_derived(view.name, mirrored)
            return
        count = self._count(source.spec, state.data) if source.spec.lock == "counter" else None
        try:
            model = source.spec.model.model_validate(state.data)
        except Exception as exc:  # e.g. a restored row of an older model
            for view in source.views:
                self._store.set_derived(view.name, self._failed(view.name, exc))
            return
        for view in source.views:
            try:
                data = self._compute(source, view, model, count)
            except Exception as exc:
                self._store.set_derived(view.name, self._failed(view.name, exc))
                continue
            self._store.set_derived(
                view.name,
                TopicState(
                    status=state.status, updated_at=state.updated_at, error=state.error, data=data
                ),
            )

    def _compute(
        self, source: _Source, view: _View, model: BaseModel, count: int | None
    ) -> dict[str, Any]:
        result = view.function(model)
        if not isinstance(result, view.model):
            raise TypeError("a view returned another model")
        data = result.model_dump(mode="json")
        if source.spec.lock == "counter":
            data["count"] = count
        validated = view.model.model_validate(data)
        if not isinstance(validated, ListView):
            return validated.model_dump(mode="json")
        known, dropped = self._known_actions(validated)
        dumped = known.model_dump(mode="json")
        previous = self._store.get(view.name)
        if dropped and (previous is None or previous.data != dumped):
            # Once per new data, not on every read of the same data; the name may be content.
            log.warning("view_action_unknown", topic=view.name)
        return dumped

    def _known_actions(self, view: ListView) -> tuple[ListView, bool]:
        """Drops each item's action that is not registered: a tap runs only what modules expose.
        Also says whether any was dropped."""
        known = set(self._registry.names())
        items = list(view.items)
        dropped = False
        for index, item in enumerate(items):
            if item.action is not None and item.action.name not in known:
                items[index] = item.model_copy(update={"action": None})
                dropped = True
        if not dropped:
            return view, False
        return view.model_copy(update={"items": items}), True

    @staticmethod
    def _count(spec: TopicSpec, data: dict[str, Any]) -> int | None:
        """The source's count on its data; None (the gate's `data: null`) when it fails."""
        if spec.count is None:  # not for a module topic (`Module` validation)
            return None
        try:
            count = spec.count(data)
        except Exception:
            return None
        return count if valid_count(count) else None

    def _failed(self, name: str, exc: Exception) -> TopicState:
        """A view `error` with the exception's class only; an error streak keeps its `since`."""
        message = f"Widok: {type(exc).__name__}"
        previous = self._store.get(name)
        if (
            previous is not None
            and previous.status == TopicStatus.ERROR
            and previous.error is not None
            and previous.error.kind == FAILURE_KIND
            and previous.error.message == message
        ):
            return previous
        log.warning("view_failed", topic=name, error=type(exc).__name__)
        error = TopicError(kind=FAILURE_KIND, message=message, since=self._clock.now())
        return TopicState(status=TopicStatus.ERROR, error=error)
