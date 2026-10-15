"""Which modules run, given the config, the platform and the services they need; and in what
order they are built.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from zerknij.config import Config
from zerknij.core.modules import Module, ServiceKey
from zerknij.platform.base import Platform


@dataclass(frozen=True)
class Disabled:
    module: Module[Any, Any]
    reason: str
    ok: bool  # True: switched off by the config; False: cannot run here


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


def _static_reason(module: Module[Any, Any], config: Config, platform: Platform) -> Disabled | None:
    if config.section(module.section) is None:
        return Disabled(module, f"Brak sekcji {module.section.id} w config.yaml", ok=True)
    available = platform.available()
    for capability in sorted(module.requires_platform):
        if capability not in available:
            return Disabled(module, f"Wymaga {capability}, niedostępne na tej platformie", ok=False)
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
                if provider is None:
                    reason = f"Wymaga {key.name}, którego nie dostarcza żaden moduł"
                elif provider.id in disabled:
                    reason = f"Wymaga {key.name} z modułu {provider.id}, który jest wyłączony"
                else:
                    continue
                disabled[module.id] = Disabled(module, reason, ok=False)
                changed = True
                break
    enabled = [module for module in modules if module.id not in disabled]
    return Resolution(
        enabled=_build_order(enabled, providers),
        disabled=tuple(disabled[m.id] for m in modules if m.id in disabled),
    )
