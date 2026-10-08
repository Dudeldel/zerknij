"""Akcja `messengers.open` (spec §9): stały adres komunikatora z `open_or_focus` (M4)."""

from typing import Any

import pytest

from deskstation.actions.messengers import MESSENGER_URLS, register_messengers_actions
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.integrations.launcher import LaunchError
from tests.helpers.opener import RecordingOpener


def make_env() -> tuple[ActionRegistry, RecordingOpener]:
    registry = ActionRegistry()
    opener = RecordingOpener()
    register_messengers_actions(registry, opener)
    return registry, opener


async def error_of(
    registry: ActionRegistry, params: dict[str, Any], *, active: bool = True
) -> ActionError:
    with pytest.raises(ActionError) as info:
        await registry.invoke("messengers.open", params, active=active)
    return info.value


def test_urls() -> None:
    assert MESSENGER_URLS == {
        "messenger": "https://www.facebook.com/messages/",
        "whatsapp": "https://web.whatsapp.com/",
    }


async def test_opens_messenger_with_match() -> None:
    registry, opener = make_env()
    assert await registry.invoke("messengers.open", {"app": "messenger"}, active=True) == {}
    assert opener.urls == ["https://www.facebook.com/messages/"]
    assert opener.matches == ["https://www.facebook.com/messages/"]


async def test_opens_whatsapp_with_match() -> None:
    registry, opener = make_env()
    assert await registry.invoke("messengers.open", {"app": "whatsapp"}, active=True) == {}
    assert opener.urls == ["https://web.whatsapp.com/"]
    assert opener.matches == ["https://web.whatsapp.com/"]


@pytest.mark.parametrize(
    "params", [{"app": "telegram"}, {"app": "messenger", "x": 1}, {}, {"app": 1}]
)
async def test_invalid_params(params: dict[str, Any]) -> None:
    registry, opener = make_env()
    assert (await error_of(registry, params)).code == "invalid_params"
    assert opener.urls == []


async def test_launch_error_is_failed() -> None:
    registry, opener = make_env()
    opener.error = LaunchError("x")
    error = await error_of(registry, {"app": "messenger"})
    assert error.code == "failed"
    assert error.message == "messengers.open: x"


async def test_action_error_from_opener_passes_unchanged() -> None:
    registry, opener = make_env()
    original = ActionError("timeout", "Chrome: brak odpowiedzi")
    opener.error = original
    assert await error_of(registry, {"app": "whatsapp"}) is original


async def test_locked_is_refused_without_open() -> None:
    registry, opener = make_env()
    assert (await error_of(registry, {"app": "messenger"}, active=False)).code == "locked"
    assert opener.urls == []
