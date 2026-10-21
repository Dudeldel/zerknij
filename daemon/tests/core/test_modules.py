import dataclasses
from typing import Any

import pytest
from pydantic import BaseModel

from zerknij.config import ApiConfig
from zerknij.core.model import Strict
from zerknij.core.modules import (
    DEFAULT_CLIENT_URL,
    CommandContext,
    CommandSpec,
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
    level: int = 1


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
        "package": __name__,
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
    assert all(isinstance(builtin, Module) for builtin in BUILTIN_MODULES)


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


def test_parts_and_command_extensions_default_to_nothing() -> None:
    parts = ModuleParts()
    assert (parts.disabled_topics, parts.on_stop, parts.optional_checks) == ({}, (), {})
    command = CommandSpec("login", "zaloguj", lambda _parser: None, lambda _args, _ctx: 0)
    assert command.parent is None
    assert (
        CommandSpec("login", "zaloguj", command.configure, command.run, parent="auth").parent
        == "auth"
    )


def test_command_context_client_url_defaults_to_the_default_api() -> None:
    ctx = CommandContext(load_config=lambda: None)  # type: ignore[arg-type, return-value]
    assert ctx.client_url() == DEFAULT_CLIENT_URL == ApiConfig().client_url
    assert CommandContext(ctx.load_config, client_url=lambda: "http://[::1]:1").client_url() == (
        "http://[::1]:1"
    )


def test_context_has_mask_and_unmask() -> None:
    removed: list[str] = []
    ctx = dataclasses.replace(_context({}), unmask=removed.append)
    ctx.unmask("s3cret")
    assert removed == ["s3cret"]
