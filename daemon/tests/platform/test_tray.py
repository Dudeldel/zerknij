"""The `TrayIcon` capability: its `Capability` member, its `Platform` field, none on Linux."""

import sys

import pytest

from zerknij.platform import Capability, Platform

if sys.platform == "linux":
    from zerknij.platform.linux import linux_platform


def test_capability_and_field() -> None:
    assert str(Capability.TrayIcon) == "TrayIcon"
    assert Platform.CAPABILITY_FIELDS["tray"] is Capability.TrayIcon
    assert Platform(name="test").tray is None
    assert Platform(name="test", tray=object()).available() == frozenset({Capability.TrayIcon})


@pytest.mark.linux_only
def test_linux_platform_has_no_tray() -> None:
    platform = linux_platform()
    assert platform.tray is None
    assert Capability.TrayIcon not in platform.available()
