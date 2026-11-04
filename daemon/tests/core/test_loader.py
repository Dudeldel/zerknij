from collections.abc import Mapping
from typing import Any, cast

import pytest
from pydantic import BaseModel

from tests.helpers.platform import fake_platform
from tests.helpers.sample_modules import sample_config, sample_module
from tests.helpers.texts import pl
from zerknij.config import config_from_raw
from zerknij.core.i18n import Message
from zerknij.core.loader import (
    SWITCHED_OFF_REASON,
    BuiltModule,
    Disabled,
    Resolution,
    build_modules,
    missing_service_reason,
    resolve,
)
from zerknij.core.modules import Module, ModuleParts, ServiceKey, TopicSpec
from zerknij.core.supervisor import PollingSource
from zerknij.platform.base import Capability

OPENER: ServiceKey[object] = ServiceKey("UrlOpener")
PLAYER: ServiceKey[object] = ServiceKey("Player")
SHELL: ServiceKey[object] = ServiceKey("Shell")
OTHER_CORE: ServiceKey[object] = ServiceKey("OtherCore")


def _resolve(modules: list[Module[Any, Any]], *, media: bool = True) -> Resolution:
    config = sample_config(modules, sections=[module.id for module in modules])
    platform = fake_platform(media=object()) if media else fake_platform()
    return resolve(modules, config, platform)


def _ids(modules: tuple[Module[Any, Any], ...]) -> list[str]:
    return [module.id for module in modules]


def _reasons(resolution: Resolution) -> dict[str, tuple[str, bool]]:
    return {d.module.id: (pl(d.reason), d.ok) for d in resolution.disabled}


def test_module_with_section_is_enabled() -> None:
    module = sample_module("alpha", requires_platform={Capability.MediaControl})
    resolution = _resolve([module])
    assert resolution.enabled == (module,)
    assert resolution.disabled == ()


def test_missing_section_disables_with_ok() -> None:
    modules = [sample_module("alpha"), sample_module("beta", default_enabled=True)]
    resolution = resolve(modules, sample_config(modules, sections=[]), fake_platform())
    assert resolution.disabled == (
        Disabled(modules[0], Message("disabled.no_section", {"section": "alpha"}), True),
    )
    assert pl(resolution.disabled[0].reason) == "Brak sekcji alpha w config.yaml"
    assert resolution.enabled == (modules[1],)


def test_missing_capability_disables_without_ok() -> None:
    module = sample_module("alpha", requires_platform={Capability.MediaControl})
    resolution = _resolve([module], media=False)
    assert resolution.enabled == ()
    assert _reasons(resolution) == {
        "alpha": ("Wymaga MediaControl, niedostępne na tej platformie", False)
    }


def test_missing_capability_with_implicit_section_is_ok() -> None:
    """A default-enabled module the config does not mention: off here, not a problem."""
    module = sample_module(
        "alpha", default_enabled=True, requires_platform={Capability.MediaControl}
    )
    resolution = resolve([module], sample_config([module], sections=[]), fake_platform())
    assert resolution.enabled == ()
    assert _reasons(resolution) == {
        "alpha": ("Wymaga MediaControl, niedostępne na tej platformie", True)
    }


def test_missing_capability_with_explicit_section_is_not_ok() -> None:
    module = sample_module(
        "alpha", default_enabled=True, requires_platform={Capability.MediaControl}
    )
    resolution = resolve([module], sample_config([module], sections=["alpha"]), fake_platform())
    assert _reasons(resolution) == {
        "alpha": ("Wymaga MediaControl, niedostępne na tej platformie", False)
    }


def test_service_of_disabled_provider_disables() -> None:
    provider = sample_module("browser", provides=[OPENER])
    consumer = sample_module("alpha", requires=[OPENER])
    modules = [provider, consumer]
    resolution = resolve(modules, sample_config(modules, sections=["alpha"]), fake_platform())
    assert resolution.enabled == ()
    assert _reasons(resolution) == {
        "browser": ("Brak sekcji browser w config.yaml", True),
        "alpha": ("Wymaga UrlOpener z modułu browser, który jest wyłączony", False),
    }


def test_service_without_provider_disables() -> None:
    resolution = _resolve([sample_module("alpha", requires=[OPENER])])
    assert _reasons(resolution) == {
        "alpha": ("Wymaga UrlOpener, którego nie dostarcza żaden moduł", False)
    }


def test_missing_service_reason_matches_the_resolution() -> None:
    provider = sample_module("browser", provides=[OPENER])
    modules = [provider]
    switched_off = resolve(modules, sample_config(modules, sections=[]), fake_platform())
    off = missing_service_reason(OPENER, switched_off)
    assert off == Message("disabled.service_off", {"service": "UrlOpener", "provider": "browser"})
    assert pl(off) == "Wymaga UrlOpener z modułu browser, który jest wyłączony"
    none = missing_service_reason(OPENER, _resolve([]))
    assert none == Message("disabled.no_service", {"service": "UrlOpener"})
    assert pl(none) == "Wymaga UrlOpener, którego nie dostarcza żaden moduł"


def test_disabling_cascades() -> None:
    top = sample_module("top", requires=[PLAYER])
    middle = sample_module(
        "middle", provides=[PLAYER], requires=[OPENER], requires_platform={Capability.Terminal}
    )
    bottom = sample_module("bottom", provides=[OPENER], requires_platform={Capability.Terminal})
    other = sample_module("other")
    resolution = _resolve([top, middle, bottom, other])
    assert resolution.enabled == (other,)
    assert _reasons(resolution) == {
        "top": ("Wymaga Player z modułu middle, który jest wyłączony", False),
        "middle": ("Wymaga Terminal, niedostępne na tej platformie", False),
        "bottom": ("Wymaga Terminal, niedostępne na tej platformie", False),
    }


def test_cascade_through_service_keeps_service_reason() -> None:
    consumer = sample_module("alpha", requires=[PLAYER])
    provider = sample_module("beta", provides=[PLAYER], requires_platform={Capability.MediaControl})
    resolution = _resolve([consumer, provider], media=False)
    assert resolution.enabled == ()
    assert _reasons(resolution) == {
        "alpha": ("Wymaga Player z modułu beta, który jest wyłączony", False),
        "beta": ("Wymaga MediaControl, niedostępne na tej platformie", False),
    }
    assert _ids(tuple(d.module for d in resolution.disabled)) == ["alpha", "beta"]


def test_optional_service_of_disabled_provider_does_not_disable() -> None:
    consumer = sample_module("alpha", optional_requires=[OPENER])
    provider = sample_module("browser", provides=[OPENER])
    modules = [consumer, provider]
    resolution = resolve(modules, sample_config(modules, sections=["alpha"]), fake_platform())
    assert resolution.enabled == (consumer,)
    assert _ids(tuple(d.module for d in resolution.disabled)) == ["browser"]


def test_optional_service_without_provider_does_not_disable() -> None:
    consumer = sample_module("alpha", optional_requires=[OPENER])
    assert _resolve([consumer]).enabled == (consumer,)


def test_order_puts_providers_first_and_keeps_input_order() -> None:
    a = sample_module("a")
    b = sample_module("b", requires=[OPENER])
    c = sample_module("c")
    d = sample_module("d", optional_requires=[PLAYER])
    e = sample_module("e", provides=[OPENER])
    f = sample_module("f", provides=[PLAYER], requires=[OPENER])
    resolution = _resolve([a, b, c, d, e, f])
    assert _ids(resolution.enabled) == ["a", "c", "e", "b", "f", "d"]


def test_order_without_dependencies_is_input_order() -> None:
    modules = [sample_module(id) for id in ("zeta", "alpha", "mu")]
    assert _ids(_resolve(modules).enabled) == ["zeta", "alpha", "mu"]


def test_duplicate_provider_raises() -> None:
    modules = [sample_module("one", provides=[OPENER]), sample_module("two", provides=[OPENER])]
    with pytest.raises(ValueError, match=r"one.*two"):
        _resolve(modules)


def test_cycle_raises() -> None:
    modules = [
        sample_module("one", provides=[OPENER], requires=[PLAYER]),
        sample_module("two", provides=[PLAYER], optional_requires=[OPENER]),
        sample_module("three"),
    ]
    with pytest.raises(ValueError, match=r"one.*two") as info:
        _resolve(modules)
    assert "three" not in str(info.value)


def test_cascade_reaches_fixpoint_against_input_order() -> None:
    top = sample_module("top", requires=[PLAYER])
    middle = sample_module("middle", provides=[PLAYER], requires=[OPENER])
    bottom = sample_module("bottom", provides=[OPENER], requires_platform={Capability.Terminal})
    resolution = _resolve([top, middle, bottom])
    assert resolution.enabled == ()
    assert _reasons(resolution) == {
        "top": ("Wymaga Player z modułu middle, który jest wyłączony", False),
        "middle": ("Wymaga UrlOpener z modułu bottom, który jest wyłączony", False),
        "bottom": ("Wymaga Terminal, niedostępne na tej platformie", False),
    }


def test_missing_section_wins_over_missing_capability() -> None:
    modules = [sample_module("alpha", requires_platform={Capability.Terminal})]
    resolution = resolve(modules, sample_config(modules, sections=[]), fake_platform())
    assert _reasons(resolution) == {"alpha": ("Brak sekcji alpha w config.yaml", True)}


def test_build_collects_built_modules_into_the_sink_until_a_failure() -> None:
    def broken(_ctx: Any) -> ModuleParts:
        raise RuntimeError("boom")

    modules = [sample_module("a"), sample_module("b", build=broken), sample_module("c")]
    resolution = _resolve(modules)
    into: list[BuiltModule] = []
    with pytest.raises(RuntimeError, match="boom"):
        build_modules(resolution, lambda _module, _services: cast(Any, None), into=into)
    assert [item.module.id for item in into] == ["a"]


def test_build_returns_what_it_built_and_fills_the_sink() -> None:
    modules = [sample_module("a"), sample_module("b")]
    resolution = _resolve(modules)
    into: list[BuiltModule] = []
    built = build_modules(resolution, lambda _module, _services: cast(Any, None), into=into)
    assert built == tuple(into)
    assert [item.module.id for item in built] == ["a", "b"]


def test_build_modules_passes_declared_core_services_only() -> None:
    shell, other = object(), object()
    received: dict[str, dict[ServiceKey[Any], object]] = {}

    def context(module: Module[Any, Any], services: Mapping[ServiceKey[Any], object]) -> Any:
        received[module.id] = dict(services)
        return None

    modules = [
        sample_module("asks", optional_requires=[SHELL]),
        sample_module("needs", requires=[OTHER_CORE]),
        sample_module("plain"),
    ]
    resolution = Resolution(enabled=tuple(modules), disabled=())
    build_modules(resolution, context, core_services={SHELL: shell, OTHER_CORE: other})
    assert received == {"asks": {SHELL: shell}, "needs": {OTHER_CORE: other}, "plain": {}}


@pytest.mark.parametrize("default_enabled", [False, True])
def test_switched_off_module_is_disabled_with_ok(default_enabled: bool) -> None:
    module = sample_module(
        "alpha", default_enabled=default_enabled, requires_platform={Capability.Terminal}
    )
    other = sample_module("beta")
    config = config_from_raw(
        {"version": 2, "alpha": {"enabled": False}, "beta": {"enabled": True}},
        source="test",
        sections=[module.section, other.section],
    )
    resolution = resolve([module, other], config, fake_platform())
    assert resolution.disabled == (Disabled(module, SWITCHED_OFF_REASON, True),)
    assert pl(SWITCHED_OFF_REASON) == "Wyłączony w config.yaml (enabled: false)"
    assert resolution.enabled == (other,)


class _Data(BaseModel):
    n: int = 0


class _Source(PollingSource):
    topic = "alpha"

    async def poll(self) -> BaseModel:
        return _Data()

    def interval(self) -> float:
        return 60.0


@pytest.mark.parametrize(
    ("topics", "parts", "problem"),
    [
        ((), ModuleParts(disabled_topics={"alpha": "x"}), "'alpha' is not declared"),
        (
            (TopicSpec("alpha", _Data),),
            ModuleParts(sources=[_Source()], disabled_topics={"alpha": "x"}),
            "'alpha' has a source",
        ),
    ],
    ids=["undeclared", "with-source"],
)
def test_disabled_topics_must_be_declared_and_without_a_source(
    topics: tuple[TopicSpec, ...], parts: ModuleParts, problem: str
) -> None:
    module = sample_module("alpha", build=lambda _ctx: parts, topics=topics)
    with pytest.raises(ValueError, match=problem):
        build_modules(_resolve([module]), lambda _module, _services: cast(Any, None))


def test_two_sources_of_one_topic_are_an_error() -> None:
    parts = ModuleParts(sources=[_Source(), _Source()])
    module = sample_module("alpha", build=lambda _ctx: parts, topics=(TopicSpec("alpha", _Data),))
    with pytest.raises(ValueError, match="'alpha' has more than one source"):
        build_modules(_resolve([module]), lambda _module, _services: cast(Any, None))
