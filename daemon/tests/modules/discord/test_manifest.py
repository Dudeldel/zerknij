"""Manifest of the discord module, asserted field by field."""

from zerknij.core.modules import TopicSpec
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.discord import MODULE
from zerknij.modules.discord.config import DISCORD_SECTION, DiscordConfig
from zerknij.modules.discord.logic import DiscordData
from zerknij.modules.discord.setup import DISCORD_SETUP
from zerknij.platform.base import Capability


def test_manifest() -> None:
    assert MODULE.id == "discord"
    assert MODULE.name == "Discord"
    assert MODULE.section is DISCORD_SECTION
    assert DISCORD_SECTION.id == "discord"
    assert DISCORD_SECTION.model is DiscordConfig
    assert DISCORD_SECTION.default_enabled is False
    assert DISCORD_SECTION.secrets_model is None
    assert len(MODULE.topics) == 1
    topic = MODULE.topics[0]
    assert topic == TopicSpec(
        "discord", DiscordData, lock="counter", count=topic.count, volatile=True
    )
    assert topic.count is not None
    assert topic.count({"unread": 5, "conversations": []}) == 5
    assert MODULE.events == ()
    assert MODULE.requires_platform == frozenset(
        {Capability.NotificationMonitor, Capability.AppLauncher}
    )
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == ()
    assert MODULE.optional_requires == ()
    assert MODULE.commands == ()
    assert MODULE.setup is DISCORD_SETUP


def test_registered() -> None:
    # The registry order is pinned once, in `tests/test_module_contract.py` (`FINAL_ORDER`).
    assert MODULE in BUILTIN_MODULES
