import dataclasses
from typing import Any

import pytest
from pydantic import BaseModel

from zerknij.core.model import Strict
from zerknij.core.modules import (
    EventSpec,
    Module,
    ModuleContext,
    ModuleParts,
    ServiceKey,
    TopicSpec,
)
from zerknij.core.sections import SectionSpec
from zerknij.modules import BUILTIN_MODULES
from zerknij.platform.base import Capability


class SampleConfig(Strict):
    enabled: bool = True


class SampleTopic(BaseModel):
    n: int = 0


OPENER: ServiceKey[str] = ServiceKey("Opener")
OTHER: ServiceKey[int] = ServiceKey("Other")


def _build(_ctx: Any) -> ModuleParts:
    return ModuleParts()


def make_module(**overrides: Any) -> Module[Any, Any]:
    fields: dict[str, Any] = {
        "id": "sample",
        "name": "Sample",
        "section": SectionSpec("sample", SampleConfig),
        "build": _build,
        "topics": (TopicSpec("sample", SampleTopic),),
        "events": (EventSpec("sample.ping"),),
    }
    fields.update(overrides)
    return Module(**fields)


def test_valid_module_constructs() -> None:
    module = make_module(
        topics=(
            TopicSpec("a", SampleTopic, lock="visible"),
            TopicSpec("b", SampleTopic, lock="counter", count=lambda d: 1),
        ),
        requires_platform=frozenset({Capability.SessionLock}),
        optional_platform=frozenset({Capability.Microphone}),
        provides=(OPENER,),
        requires=(OTHER,),
    )
    assert module.id == "sample"
    assert module.topics[0].lock == "visible"
    assert BUILTIN_MODULES == ()


@pytest.mark.parametrize(
    "overrides",
    [
        {"id": "other"},
        {"topics": (TopicSpec("x", SampleTopic), TopicSpec("x", SampleTopic))},
        {"events": (EventSpec("k"), EventSpec("k"))},
        {"topics": (TopicSpec("x", SampleTopic, lock="counter"),)},
        {"topics": (TopicSpec("x", SampleTopic, lock="hidden", count=lambda d: 0),)},
        {"topics": (TopicSpec("x", SampleTopic, lock="visible", count=lambda d: 0),)},
        {"provides": (OPENER,), "requires": (OPENER,)},
        {"provides": (OPENER,), "optional_requires": (OPENER,)},
        {
            "requires_platform": frozenset({Capability.Terminal}),
            "optional_platform": frozenset({Capability.Terminal}),
        },
    ],
)
def test_invalid_module_raises_naming_it(overrides: dict[str, Any]) -> None:
    section_id = "other" if overrides.get("id") else "sample"
    with pytest.raises(ValueError, match=repr(overrides.get("id", section_id))):
        make_module(**overrides)


def _context(services: dict[ServiceKey[Any], object]) -> ModuleContext[SampleConfig, Any]:
    fields = {f.name: None for f in dataclasses.fields(ModuleContext)}
    fields.update(config=SampleConfig(), max_items=5, services=services)
    return ModuleContext(**fields)


def test_service_lookup() -> None:
    ctx = _context({OPENER: "xdg"})
    assert ctx.service(OPENER) == "xdg"
    assert ctx.optional_service(OPENER) == "xdg"
    assert ctx.optional_service(OTHER) is None
    with pytest.raises(KeyError):
        ctx.service(OTHER)
