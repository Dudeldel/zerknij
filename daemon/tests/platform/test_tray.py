"""The `TrayIcon` capability: its `Capability` member and its `Platform` field.

`linux_platform()` builds one: `tests/platform/linux/test_tray.py`.
"""

from zerknij.platform import Capability, Platform


def test_capability_and_field() -> None:
    assert str(Capability.TrayIcon) == "TrayIcon"
    assert Platform.CAPABILITY_FIELDS["tray"] is Capability.TrayIcon
    assert Platform(name="test").tray is None
    assert Platform(name="test", tray=object()).available() == frozenset({Capability.TrayIcon})
