"""Actions `mic.*` (M7, spec §9)."""

from pathlib import Path
from typing import Any

import pytest

from tests.helpers.fake_pactl import SECRET, FakePactl, install_fake_pactl
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.modules.mic.actions import register_mic_actions
from zerknij.modules.mic.source import MicSource
from zerknij.platform.linux.microphone import LinuxMicrophone

pytestmark = pytest.mark.linux_only


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakePactl:
    return install_fake_pactl(tmp_path, monkeypatch)


def make_registry(microphone: LinuxMicrophone) -> ActionRegistry:
    registry = ActionRegistry()
    register_mic_actions(registry, MicSource(microphone))
    return registry


@pytest.fixture
def registry(fake: FakePactl) -> ActionRegistry:
    return make_registry(fake.microphone())


async def invoke(
    registry: ActionRegistry,
    name: str,
    params: dict[str, Any] | None = None,
    *,
    active: bool = True,
) -> dict[str, Any]:
    return await registry.invoke(name, params or {}, active=active)


async def error_of(
    registry: ActionRegistry,
    name: str,
    params: dict[str, Any] | None = None,
    *,
    active: bool = True,
) -> ActionError:
    with pytest.raises(ActionError) as excinfo:
        await invoke(registry, name, params, active=active)
    return excinfo.value


def test_registered_names(registry: ActionRegistry) -> None:
    assert registry.names() == ["mic.set_mute", "mic.toggle_mute"]


async def test_toggle_mute(registry: ActionRegistry, fake: FakePactl) -> None:
    assert await invoke(registry, "mic.toggle_mute") == {"muted": True}
    assert await invoke(registry, "mic.toggle_mute") == {"muted": False}


async def test_set_mute(registry: ActionRegistry, fake: FakePactl) -> None:
    assert await invoke(registry, "mic.set_mute", {"muted": True}) == {"muted": True}
    assert await invoke(registry, "mic.set_mute", {"muted": False}) == {"muted": False}


@pytest.mark.parametrize("params", [{"muted": "yes"}, {"muted": 1}, {}, {"muted": True, "x": 1}])
async def test_set_mute_rejects_bad_params(
    registry: ActionRegistry, params: dict[str, Any]
) -> None:
    assert (await error_of(registry, "mic.set_mute", params)).code == "invalid_params"


async def test_toggle_mute_rejects_params(registry: ActionRegistry) -> None:
    assert (await error_of(registry, "mic.toggle_mute", {"x": 1})).code == "invalid_params"


async def test_missing_program_is_unavailable(tmp_path: Path) -> None:
    registry = make_registry(LinuxMicrophone(pactl=str(tmp_path / "nie-ma")))
    for name, params in (("mic.toggle_mute", {}), ("mic.set_mute", {"muted": True})):
        error = await error_of(registry, name, params)
        assert (error.code, error.message) == ("unavailable", "pactl: brak programu")


async def test_pactl_failure_is_failed(registry: ActionRegistry, fake: FakePactl) -> None:
    fake.set_state(mode="fail")
    error = await error_of(registry, "mic.toggle_mute")
    assert (error.code, error.message) == ("failed", "pactl: kod wyjścia 1")
    assert SECRET not in error.message


async def test_locked_without_calling_pactl(registry: ActionRegistry, fake: FakePactl) -> None:
    for name, params in (("mic.toggle_mute", {}), ("mic.set_mute", {"muted": True})):
        assert (await error_of(registry, name, params, active=False)).code == "locked"
    assert fake.calls() == []
