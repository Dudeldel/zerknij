"""Temat `discord` i akcja `discord.open` w daemonie (zadanie D2 Discorda)."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from deskstation.api.schema import TOPIC_MODELS
from deskstation.config import DiscordConfig
from deskstation.core.actions import ActionError
from deskstation.core.topics import ErrorKind, TopicStatus
from deskstation.sources.discord_logic import DiscordData
from tests.test_app import NO_BUS, make_daemon


def test_topic_between_messengers_and_mail_and_volatile(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", discord=DiscordConfig())
    try:
        names = daemon.store.names()
        assert names.index("messengers") + 1 == names.index("discord") == names.index("mail") - 1
        assert daemon.store.is_volatile("discord")
        assert "discord.open" in daemon.registry.names()
    finally:
        daemon.db.close()


async def test_without_section_topic_is_disabled_and_action_unavailable(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        names = daemon.store.names()
        assert names.index("messengers") + 1 == names.index("discord") == names.index("mail") - 1
        state = daemon.store.get("discord")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error.kind == ErrorKind.CONFIG
        assert state.error.message == "Brak sekcji discord w config.yaml"
        with pytest.raises(ActionError) as info:
            await daemon.registry.invoke("discord.open", {}, active=True)
        assert info.value.code == "unavailable"
    finally:
        daemon.db.close()


async def test_action_launches_discord(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", discord=DiscordConfig())
    calls: list[tuple[list[str], bool]] = []

    async def launch(
        argv: Sequence[str], *, env: Mapping[str, str] | None = None, login_shell: bool = False
    ) -> None:
        calls.append((list(argv), login_shell))

    monkeypatch.setattr(daemon.launcher, "launch", launch)
    try:
        assert await daemon.registry.invoke("discord.open", {}, active=True) == {}
        assert calls == [(["discord"], True)]
    finally:
        daemon.db.close()


def test_schema_has_discord_model() -> None:
    assert TOPIC_MODELS["discord"] is DiscordData
