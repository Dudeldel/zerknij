"""Small sample modules and a config for them, for tests of the module machinery."""

from collections.abc import Callable, Iterable, Sequence
from typing import Any

from zerknij.config import Config, config_from_raw
from zerknij.core.model import Strict
from zerknij.core.modules import Module, ModuleContext, ModuleParts, ServiceKey, TopicSpec
from zerknij.core.sections import SectionSpec
from zerknij.platform.base import Capability


class SampleConfig(Strict):
    level: int = 1


def _build(_ctx: Any) -> ModuleParts:
    return ModuleParts()


def sample_module(
    id: str,
    *,
    build: Callable[[ModuleContext[Any, Any]], ModuleParts] = _build,
    topics: Sequence[TopicSpec] = (),
    default_enabled: bool = False,
    requires_platform: Iterable[Capability] = (),
    provides: Sequence[ServiceKey[Any]] = (),
    requires: Sequence[ServiceKey[Any]] = (),
    optional_requires: Sequence[ServiceKey[Any]] = (),
) -> Module[Any, Any]:
    return Module(
        id=id,
        name=id.capitalize(),
        package=__name__,
        section=SectionSpec(id, SampleConfig, default_enabled=default_enabled),
        build=build,
        topics=tuple(topics),
        requires_platform=frozenset(requires_platform),
        provides=tuple(provides),
        requires=tuple(requires),
        optional_requires=tuple(optional_requires),
    )


def sample_config(modules: Sequence[Module[Any, Any]], *, sections: Iterable[str]) -> Config:
    """A config with an empty section for each id in `sections`, knowing all `modules`."""
    return config_from_raw(
        {"version": 2, **{id: {} for id in sections}},
        source="test",
        sections=[module.section for module in modules],
    )
