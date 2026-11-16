"""Media: the `media` topic from an MPRIS player and the `media.*` actions."""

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
from zerknij.modules.media.actions import register_media_actions
from zerknij.modules.media.checks import media_checks
from zerknij.modules.media.config import MEDIA_SECTION, MediaConfig
from zerknij.modules.media.source import MediaData, MediaSource
from zerknij.platform.base import Capability

__all__ = ["MEDIA_SECTION", "MODULE"]


def _build(ctx: ModuleContext[MediaConfig, SecretsModel]) -> ModuleParts:
    media = ctx.platform.media
    assert media is not None  # `requires_platform`
    source = MediaSource(ctx.config, media)
    register_media_actions(ctx.registry, source)
    return ModuleParts(sources=[source], checks=media_checks(ctx.config, media))


MODULE: Module[MediaConfig, SecretsModel] = Module(
    id="media",
    name="Muzyka",
    package=__name__,
    section=MEDIA_SECTION,
    build=_build,
    # M7: hidden while locked (titles are content).
    topics=(TopicSpec("media", MediaData),),
    widgets=(
        WidgetSpec(
            "player",
            fixed_topics("media"),
            (4, 3),
            (6, 4),
            defaults=(DefaultPlacement("music", 0),),
            icon="music_note",
        ),
    ),
    requires_platform=frozenset({Capability.MediaControl}),
)
