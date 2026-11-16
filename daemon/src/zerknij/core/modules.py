"""The module contract: what a module declares and what the daemon hands it."""

from __future__ import annotations

import argparse
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Generic, Literal, Protocol, TypeVar

from pydantic import BaseModel

from zerknij.core.sections import C, S, SectionSpec

if TYPE_CHECKING:
    import httpx
    from aiohttp import web

    from zerknij.core.actions import ActionRegistry
    from zerknij.core.checks import Check
    from zerknij.core.clock import Clock
    from zerknij.core.db import Database
    from zerknij.core.events import EventBus
    from zerknij.core.seen import SeenStore
    from zerknij.core.setup import SetupSpec
    from zerknij.core.store import StateStore
    from zerknij.core.supervisor import EventSource, PollingSource, Supervisor
    from zerknij.core.views import ViewShape
    from zerknij.hubs.base import ExtensionHub
    from zerknij.platform.base import Capability, Platform

T = TypeVar("T")

LockPolicy = Literal["visible", "counter", "hidden"]


@dataclass(frozen=True)
class TopicSpec:
    name: str
    model: type[BaseModel]
    lock: LockPolicy = "hidden"
    count: Callable[[dict[str, Any]], int] | None = None  # required iff lock == "counter"
    volatile: bool = False
    # Views for the generic widgets (`zerknij.core.views`): shape -> a function from the validated
    # topic model to that shape's model. The catalog derives a topic `view.<topic>.<shape>` from
    # each, with this topic's lock policy. `Any`: a function typed for the module's own model.
    views: Mapping[ViewShape, Callable[[Any], BaseModel]] = field(
        default_factory=lambda: MappingProxyType({}), hash=False
    )


@dataclass(frozen=True)
class DefaultPlacement:
    """A widget instance of the default layout: its screen and its position in the screen's list."""

    screen: str  # start, comm, work, agents, system, music or macros
    order: int
    options: Mapping[str, Any] = field(default_factory=dict)


# Maps a widget's validated options to the topics it reads.
WidgetTopics = Callable[[Mapping[str, Any]], tuple[str, ...]]
# `WidgetSpec` has a field named `type`, which hides the builtin inside its body.
OptionsModel = type[BaseModel]


def fixed_topics(*names: str) -> WidgetTopics:
    """`WidgetSpec.topics` of a widget that reads the same topics whatever its options."""
    return lambda options: names


@dataclass(frozen=True)
class WidgetSpec:
    """A widget type a display screen can hold.

    `topics` maps the widget's validated options (`options` as a dict) to the topics it reads;
    sizes are `(columns, rows)` on the layout grid. `icon` is a macro icon name
    (`protocol/macro_icons.json`) the settings panel's layout editor shows for the type.
    """

    type: str
    topics: WidgetTopics
    min_size: tuple[int, int]
    max_size: tuple[int, int]
    # The widget's options as a strict model; None: the widget takes no options.
    options: OptionsModel | None = None
    defaults: tuple[DefaultPlacement, ...] = ()
    icon: str = field(default="dashboard", kw_only=True)

    def __post_init__(self) -> None:
        if not (
            1 <= self.min_size[0] <= self.max_size[0] and 1 <= self.min_size[1] <= self.max_size[1]
        ):
            raise ValueError(f"widget {self.type!r}: min_size must fit within max_size")


@dataclass(frozen=True)
class EventSpec:
    kind: str
    locked_fields: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ServiceKey(Generic[T]):  # noqa: UP046 - T is shared with the module-level helpers
    """Typed key of a service one module provides to others."""

    name: str  # e.g. "UrlOpener"


class SectionReader(Protocol):
    """The loaded config as a module command reads it: by section."""

    def section(self, spec: SectionSpec[C, Any]) -> C | None: ...


# The default `api.listen` (`ApiConfig.listen`) and the daemon's address for local clients with it.
DEFAULT_LISTEN = "127.0.0.1:8765"
DEFAULT_CLIENT_URL = f"http://{DEFAULT_LISTEN}"


def _default_client_url() -> str:
    return DEFAULT_CLIENT_URL


@dataclass(frozen=True)
class CommandContext:
    """What the CLI hands a module command's `run`."""

    # Loads config.yaml (a v1 file migrated in memory, nothing written); a config error is a
    # `ModuleConfigError` with its readable message.
    load_config: Callable[[], SectionReader]
    # The daemon's address for local clients (`http://host:port`) from the config's `api`
    # section, read on demand; with an unreadable config the address of the default `api`.
    client_url: Callable[[], str] = _default_client_url


@dataclass(frozen=True)
class CommandSpec:
    name: str
    help: str
    configure: Callable[[argparse.ArgumentParser], None]
    run: Callable[[argparse.Namespace, CommandContext], int]  # returns the exit code
    parent: str | None = None  # a command group, e.g. "auth" -> `zerknij auth <name>`


DoctorCheck = Callable[[], Awaitable[Sequence["Check"]]]


@dataclass(frozen=True)
class ModuleParts:
    sources: Sequence[PollingSource | EventSource] = ()
    services: Mapping[ServiceKey[Any], object] = field(default_factory=dict)
    routes: Sequence[web.RouteDef] = ()
    hubs: Sequence[ExtensionHub] = ()
    checks: Sequence[DoctorCheck] = ()
    # Run by `doctor` only when it gets the named option (e.g. "discover-repos").
    optional_checks: Mapping[str, DoctorCheck] = field(default_factory=dict)
    # Declared topics without a source because an optional subsection is missing -> reason.
    disabled_topics: Mapping[str, str] = field(default_factory=dict)
    on_start: Sequence[Callable[[], None]] = ()
    # Awaited in parallel with the API server stop, before the supervisor stops, each for at most
    # the server's `STOP_MAX_S`; an exception (also the timeout) is logged by its class name.
    on_stop: Sequence[Callable[[], Awaitable[None]]] = ()
    # Run in reverse order on stop.
    closers: Sequence[Callable[[], Awaitable[None] | None]] = ()
    # What the module's wizard handlers get as `SetupContext.state` while the module runs (e.g.
    # its hub or source); None without a wizard that needs it.
    setup_state: object | None = None


@dataclass(frozen=True)
class ModuleContext(Generic[C, S]):  # noqa: UP046 - keeps the C/S TypeVars shared with the module
    config: C
    secrets: S | None
    max_items: int
    clock: Clock
    store: StateStore
    events: EventBus
    seen: SeenStore
    registry: ActionRegistry
    supervisor: Supervisor
    db: Database
    platform: Platform
    http: Callable[[], httpx.AsyncClient]  # tracked; closed by the daemon
    mask: Callable[[str], None]  # adds a runtime secret to the log masker
    # Removes a runtime secret from the log masker; not reference counted (one call removes it
    # even when another module also added it).
    unmask: Callable[[str], None]
    services: Mapping[ServiceKey[Any], object]  # only the declared requires/optional_requires
    # The daemon's address for local clients (`http://host:port`, from `api.listen`), e.g. for
    # what a hook script posts to.
    client_url: str

    def service(self, key: ServiceKey[T]) -> T:
        """A declared service; `KeyError` for an undeclared or missing required key."""
        return self.services[key]  # type: ignore[return-value]

    def optional_service(self, key: ServiceKey[T]) -> T | None:
        return self.services.get(key)  # type: ignore[return-value]


class ModuleConfigError(Exception):
    """Human-readable problem with a module's configuration; becomes a `StartupError` (exit 2)."""


@dataclass(frozen=True)
class Module(Generic[C, S]):  # noqa: UP046 - keeps the C/S TypeVars shared with the module
    id: str
    name: str
    # The module's import name (manifests pass `__name__`); its text catalogs are in `i18n/`.
    package: str
    section: SectionSpec[C, S]
    build: Callable[[ModuleContext[C, S]], ModuleParts]
    topics: tuple[TopicSpec, ...] = ()
    events: tuple[EventSpec, ...] = ()
    widgets: tuple[WidgetSpec, ...] = ()
    requires_platform: frozenset[Capability] = frozenset()
    optional_platform: frozenset[Capability] = frozenset()
    provides: tuple[ServiceKey[Any], ...] = ()
    requires: tuple[ServiceKey[Any], ...] = ()
    optional_requires: tuple[ServiceKey[Any], ...] = ()
    commands: tuple[CommandSpec, ...] = ()
    # The settings panel's setup wizard (`zerknij.core.setup`); None: the form only.
    setup: SetupSpec | None = None

    def __post_init__(self) -> None:
        def fail(problem: str) -> None:
            raise ValueError(f"module {self.id!r}: {problem}")

        if self.id != self.section.id:
            fail(f"id differs from the section id {self.section.id!r}")
        names = [t.name for t in self.topics]
        if len(set(names)) != len(names):
            fail("duplicate topic names")
        kinds = [e.kind for e in self.events]
        if len(set(kinds)) != len(kinds):
            fail("duplicate event kinds")
        types = [w.type for w in self.widgets]
        if len(set(types)) != len(types):
            fail("duplicate widget types")
        for topic in self.topics:
            if topic.name.startswith("view."):  # `zerknij.core.views.VIEW_PREFIX`
                fail(f"topic {topic.name!r}: the 'view.' prefix is for derived views")
            if topic.lock == "counter" and topic.count is None:
                fail(f"counter topic {topic.name!r} has no count")
            if topic.lock != "counter" and topic.count is not None:
                fail(f"topic {topic.name!r} has count but is not a counter")
            if unknown := set(topic.views) - {"list", "value", "counter"}:
                fail(f"topic {topic.name!r} has unknown view shapes {sorted(unknown)}")
        if set(self.provides) & (set(self.requires) | set(self.optional_requires)):
            fail("a service is both provided and required")
        if self.requires_platform & self.optional_platform:
            fail("requires_platform and optional_platform overlap")
