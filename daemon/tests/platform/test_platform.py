"""Platform skeleton: capabilities, `current_platform()`, `linux_platform()` overrides."""

import sys

import pytest

from tests.helpers.platform import fake_platform
from zerknij.platform import Capability, Platform, current_platform

if sys.platform == "linux":
    from zerknij.platform import linux as linux_platform_module
    from zerknij.platform.linux import linux_platform


def test_available_lists_only_fields_that_are_set() -> None:
    platform = Platform(name="test", media=object(), stats=object())
    assert platform.available() == frozenset({Capability.MediaControl, Capability.SystemStats})


def test_empty_platform_has_no_capabilities() -> None:
    assert Platform(name="test").available() == frozenset()


def test_every_capability_has_a_field() -> None:
    every = {name: object() for name in Platform.CAPABILITY_FIELDS}
    assert Platform(name="test", **every).available() == frozenset(Capability)


def test_capability_value_is_the_readable_name() -> None:
    assert str(Capability.SessionLock) == "SessionLock"
    assert f"Brak {Capability.NotificationMonitor}" == "Brak NotificationMonitor"


@pytest.mark.linux_only
def test_current_platform_on_linux() -> None:
    assert current_platform().name == "linux"


@pytest.mark.windows_only
def test_current_platform_on_windows() -> None:
    assert current_platform().name == "windows"


def test_current_platform_rejects_other_systems(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "darwin")
    with pytest.raises(RuntimeError, match="darwin"):
        current_platform()


@pytest.mark.linux_only
def test_linux_platform_override_replaces_capability() -> None:
    fake = object()
    platform = linux_platform(media=fake)
    assert platform.name == "linux"
    assert platform.media is fake


@pytest.mark.linux_only
def test_linux_platform_builds_no_default_for_an_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*args: object, **kwargs: object) -> object:
        raise AssertionError("default built despite an override")

    monkeypatch.setattr(linux_platform_module, "LinuxMediaControl", refuse)
    monkeypatch.setattr(linux_platform_module, "LinuxSystemStats", refuse)
    platform = linux_platform(media=None, stats=None)
    assert platform.media is None
    assert platform.stats is None


@pytest.mark.linux_only
def test_linux_platform_rejects_unknown_override() -> None:
    with pytest.raises(TypeError):
        linux_platform(teleport=object())


def test_fake_platform_has_only_given_capabilities() -> None:
    fake = object()
    platform = fake_platform(microphone=fake)
    assert platform.name == "test"
    assert platform.microphone is fake
    assert platform.available() == frozenset({Capability.Microphone})
