"""The `discord` topic and the `discord.open` action in the daemon (Discord task D2)."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from tests.test_app import NO_BUS, make_daemon
from zerknij.api.schema import TOPIC_MODELS
from zerknij.core.actions import ActionError
from zerknij.core.topics import ErrorKind, TopicStatus
from zerknij.modules.discord.config import DiscordConfig
from zerknij.modules.discord.logic import DiscordData

pytestmark = pytest.mark.linux_only


def test_topic_after_system_before_macros_and_volatile(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", discord=DiscordConfig())
    try:
        names = daemon.store.names()
        assert names.index("system") + 1 == names.index("discord") == names.index("macros") - 1
        assert daemon.store.is_volatile("discord")
        assert "discord.open" in daemon.registry.names()
    finally:
        daemon.db.close()


async def test_without_section_topic_is_disabled_and_action_unavailable(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        state = daemon.store.get("discord")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error.kind == ErrorKind.CONFIG
        assert state.error.message == "Brak sekcji discord w config.yaml"
        # Deliberate: the action exists only while the module runs.
        assert "discord.open" not in daemon.registry.names()
        with pytest.raises(ActionError) as info:
            await daemon.registry.invoke("discord.open", {}, active=True)
        assert info.value.code == "unknown_action"
    finally:
        daemon.db.close()


async def test_action_launches_discord(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", discord=DiscordConfig())
    calls: list[tuple[list[str], bool]] = []

    async def launch(
        argv: Sequence[str], *, env: Mapping[str, str] | None = None, login_shell: bool = False
    ) -> None:
        calls.append((list(argv), login_shell))

    monkeypatch.setattr(daemon.platform.launcher, "launch", launch)
    try:
        assert await daemon.registry.invoke("discord.open", {}, active=True) == {}
        assert calls == [(["discord"], True)]
    finally:
        daemon.db.close()


def test_schema_has_discord_model() -> None:
    assert TOPIC_MODELS["discord"] is DiscordData
