"""Core Audio through pycaw/comtypes: the default capture endpoint (`CoreAudioEndpoint`) and the
default-device notifications (`DeviceNotifier`).

Imported only on the microphone's COM thread (`microphone.WindowsMicrophone`), never at the top of
another module. comtypes initialises COM on the thread that first imports it, in the apartment
from `sys.coinit_flags`; pywin32 (`pythoncom`, imported by the Task Scheduler adapter) has already
made the main thread single-threaded (STA), so importing comtypes there fails with
`RPC_E_CHANGED_MODE`. The flags are set to the multithreaded apartment (MTA) below, before the
first import (LMic2).

Callbacks (`IAudioEndpointVolumeCallback`, `IMMNotificationClient`) run on COM pool threads; they
only pass the event on and never call the endpoint.
"""

import sys

assert sys.platform == "win32"

# COINIT_MULTITHREADED, before comtypes is first imported (not in typeshed).
sys.coinit_flags = 0  # type: ignore[attr-defined]

from collections.abc import Callable
from typing import Any

import comtypes
from comtypes import GUID, COMError
from pycaw.api.endpointvolume import IAudioEndpointVolume
from pycaw.api.mmdeviceapi.depend.structures import PROPERTYKEY
from pycaw.callbacks import AudioEndpointVolumeCallback, MMNotificationClient
from pycaw.constants import STGM, EDataFlow, ERole
from pycaw.utils import AudioUtilities

# `GetDefaultAudioEndpoint` without a default endpoint of that flow and role.
E_NOTFOUND = 0x80070490
# `DEVPKEY_Device_FriendlyName` ("Mikrofon (SM100K)") and `DEVPKEY_Device_DeviceDesc` (the
# fallback pycaw uses too).
_DEVICE_PROPERTIES = GUID("{a45c254e-df1c-4efd-8020-67d146a850e0}")
_FRIENDLY_NAME_PID = 14
_DEVICE_DESC_PID = 2
UNNAMED = "Mikrofon"


def default_capture_endpoint() -> "CoreAudioEndpoint | None":
    """The default capture endpoint (eCapture, eMultimedia, as `AudioUtilities.GetMicrophone`), or
    None without one."""
    enumerator = AudioUtilities.GetDeviceEnumerator()
    try:
        device = enumerator.GetDefaultAudioEndpoint(
            EDataFlow.eCapture.value, ERole.eMultimedia.value
        )
    except COMError as exc:
        if exc.hresult & 0xFFFFFFFF == E_NOTFOUND:
            return None
        raise
    if not device:
        return None
    volume = device.Activate(IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None)
    return CoreAudioEndpoint(device, volume.QueryInterface(IAudioEndpointVolume))


def default_device_notifier() -> "DeviceNotifier":
    """Default-device notifications on an enumerator of their own, independent of any endpoint."""
    return DeviceNotifier(AudioUtilities.GetDeviceEnumerator())


def _text_property(store: Any, pid: int) -> str | None:
    key = PROPERTYKEY()
    key.fmtid = _DEVICE_PROPERTIES
    key.pid = pid
    value = store.GetValue(key)
    try:
        text = value.GetValue()
    finally:
        value.clear()
    return text if isinstance(text, str) and text else None


class _VolumeCallback(AudioEndpointVolumeCallback):  # type: ignore[misc]
    def __init__(self, notify: Callable[[], None]) -> None:
        super().__init__()
        self._notify = notify

    def on_notify(
        self,
        new_volume: float,
        new_mute: int,
        event_context: Any,
        channels: int,
        channel_volumes: list[float],
    ) -> None:
        self._notify()


class _DeviceCallback(MMNotificationClient):  # type: ignore[misc]
    def __init__(self, notify: Callable[[str, str], None]) -> None:
        super().__init__()
        self._notify = notify

    def on_default_device_changed(
        self, flow: str, flow_id: int, role: str, role_id: int, default_device_id: str | None
    ) -> None:
        self._notify(flow, role)


class CoreAudioEndpoint:
    """One capture endpoint (`IMMDevice`) and its `IAudioEndpointVolume`. COM thread only, except
    the callback."""

    def __init__(self, device: Any, volume: Any) -> None:
        self._device = device
        self._volume = volume
        self._callback: _VolumeCallback | None = None

    def name(self) -> str:
        """The friendly name, read on its own (pycaw's `CreateDevice` reads every property and
        warns about unreadable ones)."""
        store = self._device.OpenPropertyStore(STGM.STGM_READ.value)
        return (
            _text_property(store, _FRIENDLY_NAME_PID)
            or _text_property(store, _DEVICE_DESC_PID)
            or UNNAMED
        )

    def get_mute(self) -> bool:
        return bool(self._volume.GetMute())

    def set_mute(self, muted: bool) -> None:
        self._volume.SetMute(int(muted), None)

    def watch(self, on_volume: Callable[[], None]) -> None:
        """Registers `on_volume` for volume and mute changes of this endpoint."""
        callback = _VolumeCallback(on_volume)
        self._volume.RegisterControlChangeNotify(callback)
        self._callback = callback

    def unwatch(self) -> None:
        callback, self._callback = self._callback, None
        if callback is not None:
            self._volume.UnregisterControlChangeNotify(callback)


class DeviceNotifier:
    """`IMMNotificationClient` on a device enumerator. COM thread only, except the callback."""

    def __init__(self, enumerator: Any) -> None:
        self._enumerator = enumerator
        self._callback: _DeviceCallback | None = None

    def watch(self, on_default_device: Callable[[str, str], None]) -> None:
        """Registers `on_default_device(flow, role)` for default-device changes (flow "eCapture"
        or "eRender", role "eConsole", "eMultimedia" or "eCommunications")."""
        callback = _DeviceCallback(on_default_device)
        self._enumerator.RegisterEndpointNotificationCallback(callback)
        self._callback = callback

    def unwatch(self) -> None:
        callback, self._callback = self._callback, None
        if callback is not None:
            self._enumerator.UnregisterEndpointNotificationCallback(callback)
