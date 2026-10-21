"""Microphone: the `mic` topic (mute state of the default source) and the `mic.*` actions."""

from zerknij.core.modules import Module, ModuleContext, ModuleParts, TopicSpec
from zerknij.core.sections import SecretsModel
from zerknij.modules.mic.actions import register_mic_actions
from zerknij.modules.mic.checks import mic_checks
from zerknij.modules.mic.config import MIC_SECTION, MicConfig
from zerknij.modules.mic.source import MicData, MicSource
from zerknij.platform.base import Capability

__all__ = ["MIC_SECTION", "MODULE"]


def _build(ctx: ModuleContext[MicConfig, SecretsModel]) -> ModuleParts:
    microphone = ctx.platform.microphone
    assert microphone is not None  # `requires_platform`
    source = MicSource(microphone)
    register_mic_actions(ctx.registry, source)
    return ModuleParts(sources=[source], checks=mic_checks(microphone))


MODULE: Module[MicConfig, SecretsModel] = Module(
    id="mic",
    name="Mikrofon",
    package=__name__,
    section=MIC_SECTION,
    build=_build,
    # M7: hidden while locked.
    topics=(TopicSpec("mic", MicData),),
    requires_platform=frozenset({Capability.Microphone}),
)
