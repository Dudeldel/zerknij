"""Which modules run, given the config, the platform and the services they need; and in what
order they are built.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from zerknij.config import Config
from zerknij.core.i18n import Message
from zerknij.core.modules import Module, ModuleContext, ModuleParts, ServiceKey
from zerknij.platform.base import Platform


@dataclass(frozen=True)
class Disabled:
    module: Module[Any, Any]
    reason: Message
    # True: switched off by the config, or a default-enabled module the config does not mention
    # that cannot run here; False: cannot run here although configured
    ok: bool


@dataclass(frozen=True)
class Resolution:
    enabled: tuple[Module[Any, Any], ...]  # in build order
    disabled: tuple[Disabled, ...]


def _providers(modules: Sequence[Module[Any, Any]]) -> dict[ServiceKey[Any], Module[Any, Any]]:
    providers: dict[ServiceKey[Any], Module[Any, Any]] = {}
    for module in modules:
        for key in module.provides:
            other = providers.setdefault(key, module)
            if other is not module:
                raise ValueError(
                    f"service {key.name!r} provided by modules {other.id!r} and {module.id!r}"
                )
    return providers


SWITCHED_OFF_REASON = Message("disabled.switched_off")


def _static_reason(module: Module[Any, Any], config: Config, platform: Platform) -> Disabled | None:
    if module.section.id in config.switched_off:
        return Disabled(module, SWITCHED_OFF_REASON, ok=True)
    if config.section(module.section) is None:
        reason = Message("disabled.no_section", {"section": module.section.id})
        return Disabled(module, reason, ok=True)
    available = platform.available()
    for capability in sorted(module.requires_platform):
        if capability not in available:
            reason = Message("disabled.no_capability", {"capability": str(capability)})
            # Present only through `default_enabled` (not written in config.yaml): nothing the
            # user asked for is missing, so not a problem; a written section is one.
            implicit = module.section.id not in config.sections
            return Disabled(module, reason, ok=implicit)
    return None


def _build_order(
    enabled: Sequence[Module[Any, Any]], providers: dict[ServiceKey[Any], Module[Any, Any]]
) -> tuple[Module[Any, Any], ...]:
    """Topological by services (providers first); among ready modules the input order wins."""
    pending = list(enabled)
    deps = {
        module.id: {
            providers[key].id
            for key in (*module.requires, *module.optional_requires)
            if key in providers and providers[key] in enabled
        }
        for module in enabled
    }
    order: list[Module[Any, Any]] = []
    done: set[str] = set()
    while pending:
        ready = next((m for m in pending if deps[m.id] <= done), None)
        if ready is None:
            ids = ", ".join(repr(m.id) for m in pending if not deps[m.id] <= done)
            raise ValueError(f"dependency cycle among modules {ids}")
        pending.remove(ready)
        order.append(ready)
        done.add(ready.id)
    return tuple(order)


def _service_reason(key: ServiceKey[Any], provider: Module[Any, Any] | None) -> Message:
    if provider is None:
        return Message("disabled.no_service", {"service": key.name})
    return Message("disabled.service_off", {"service": key.name, "provider": provider.id})


def missing_service_reason(key: ServiceKey[Any], resolution: Resolution) -> Message:
    """Why something that requires `key` cannot run, worded as `resolve` words it for a module.

    For a service that no built module provides: its provider is disabled, or there is none.
    """
    provider = next((d.module for d in resolution.disabled if key in d.module.provides), None)
    return _service_reason(key, provider)


def resolve(modules: Sequence[Module[Any, Any]], config: Config, platform: Platform) -> Resolution:
    """Splits `modules` into enabled (in build order) and disabled with a reason. Pure."""
    providers = _providers(modules)
    disabled: dict[str, Disabled] = {}
    for module in modules:
        static = _static_reason(module, config, platform)
        if static is not None:
            disabled[module.id] = static
    changed = True
    while changed:
        changed = False
        for module in modules:
            if module.id in disabled:
                continue
            for key in module.requires:
                provider = providers.get(key)
                if provider is not None and provider.id not in disabled:
                    continue
                reason = _service_reason(key, provider)
                disabled[module.id] = Disabled(module, reason, ok=False)
                changed = True
                break
    enabled = [module for module in modules if module.id not in disabled]
    return Resolution(
        enabled=_build_order(enabled, providers),
        disabled=tuple(disabled[m.id] for m in modules if m.id in disabled),
    )


@dataclass(frozen=True)
class BuiltModule:
    module: Module[Any, Any]
    parts: ModuleParts


def _check_parts(module: Module[Any, Any], parts: ModuleParts) -> None:
    def fail(problem: str) -> None:
        raise ValueError(f"module {module.id!r}: {problem}")

    provided = set(parts.services)
    declared = set(module.provides)
    if provided != declared:
        missing = ", ".join(sorted(key.name for key in declared - provided))
        extra = ", ".join(sorted(key.name for key in provided - declared))
        fail(f"services differ from provides (missing: {missing or '-'}; extra: {extra or '-'})")
    topics = {topic.name: topic for topic in module.topics}
    seen: set[str] = set()
    for source in parts.sources:
        topic = topics.get(source.topic)
        if source.topic in seen:
            fail(f"source topic {source.topic!r} has more than one source")
        seen.add(source.topic)
        if topic is None:
            fail(f"source topic {source.topic!r} is not declared")
        elif topic.volatile != source.volatile:
            fail(f"source topic {source.topic!r} differs from its declaration in volatile")
    with_source = {source.topic for source in parts.sources}
    for name in parts.disabled_topics:
        if name not in topics:
            fail(f"disabled topic {name!r} is not declared")
        elif name in with_source:
            fail(f"disabled topic {name!r} has a source")


_NO_SERVICES: Mapping[ServiceKey[Any], object] = MappingProxyType({})


def build_modules(
    resolution: Resolution,
    context: Callable[
        [Module[Any, Any], Mapping[ServiceKey[Any], object]], ModuleContext[Any, Any]
    ],
    *,
    into: list[BuiltModule] | None = None,
    core_services: Mapping[ServiceKey[Any], object] = _NO_SERVICES,
) -> tuple[BuiltModule, ...]:
    """Builds the enabled modules in order; each gets only the services it declares.

    `core_services` (`contracts.desktop.CORE_SERVICES`, only from the daemon) seed the services
    the modules may receive, next to those of the modules built before.

    Exceptions from `build` (e.g. `ModuleConfigError`) go to the caller. The modules built
    before the failure are then lost with the return value, so a caller that has to close
    them passes `into`: each module is appended to it as soon as it is built and its parts
    match its declaration, and on an exception the caller runs the closers of what `into`
    holds.
    """
    services: dict[ServiceKey[Any], object] = dict(core_services)
    built: list[BuiltModule] = [] if into is None else into
    start = len(built)
    for module in resolution.enabled:
        wanted = (*module.requires, *module.optional_requires)
        parts = module.build(
            context(module, {key: services[key] for key in wanted if key in services})
        )
        _check_parts(module, parts)
        services.update(parts.services)
        built.append(BuiltModule(module, parts))
    return tuple(built[start:])
