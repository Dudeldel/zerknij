"""Computer stats: the volatile `system` topic (CPU, memory, temperature, network, disk)."""

from zerknij.core.modules import (
    DefaultPlacement,
    Module,
    ModuleContext,
    ModuleParts,
    TopicSpec,
    WidgetSpec,
    fixed_topics,
)
from zerknij.core.sections import SecretsModel
from zerknij.modules.system.checks import system_checks
from zerknij.modules.system.config import SYSTEM_SECTION, SystemConfig
from zerknij.modules.system.source import SystemData, SystemSource
from zerknij.platform.base import Capability

__all__ = ["MODULE", "SYSTEM_SECTION"]


def _build(ctx: ModuleContext[SystemConfig, SecretsModel]) -> ModuleParts:
    stats = ctx.platform.stats
    assert stats is not None  # `requires_platform`
    return ModuleParts(sources=[SystemSource(stats)], checks=system_checks(stats))


MODULE: Module[SystemConfig, SecretsModel] = Module(
    id="system",
    name="Komputer",
    package=__name__,
    section=SYSTEM_SECTION,
    build=_build,
    # Hidden while locked; volatile: kept only in memory, process names never reach SQLite.
    topics=(TopicSpec("system", SystemData, volatile=True),),
    widgets=(
        WidgetSpec(
            "cpu",
            fixed_topics("system"),
            (2, 2),
            (6, 4),
            defaults=(DefaultPlacement("system", 0),),
            icon="memory",
        ),
        WidgetSpec(
            "memory",
            fixed_topics("system"),
            (2, 2),
            (6, 4),
            defaults=(DefaultPlacement("system", 1),),
            icon="database",
        ),
        WidgetSpec(
            "temperature",
            fixed_topics("system"),
            (2, 2),
            (6, 4),
            defaults=(DefaultPlacement("system", 2),),
            icon="monitoring",
        ),
        WidgetSpec(
            "network",
            fixed_topics("system"),
            (2, 2),
            (6, 4),
            defaults=(DefaultPlacement("system", 3),),
            icon="language",
        ),
        WidgetSpec(
            "disk",
            fixed_topics("system"),
            (2, 1),
            (6, 1),
            defaults=(DefaultPlacement("system", 4),),
            icon="folder",
        ),
        WidgetSpec(
            "processes",
            fixed_topics("system"),
            (2, 3),
            (3, 4),
            defaults=(DefaultPlacement("system", 5),),
            icon="terminal",
        ),
    ),
    requires_platform=frozenset({Capability.SystemStats}),
)
