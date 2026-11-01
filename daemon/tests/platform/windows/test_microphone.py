"""Microphone on Windows (`WindowsMicrophone`) on a fake capture endpoint and a fake notifier.

The COM thread is real; the endpoint factory, its endpoints and the default-device notifier are
fakes with the adapter's shapes (endpoint: `name`, `get_mute`, `set_mute`, `watch`, `unwatch`;
notifier: `watch`, `unwatch`). Notifications come from threads of their own, as Core Audio calls
its callbacks on COM pool threads.
"""

import asyncio
import threading
from collections.abc import Callable

import pytest

from tests.helpers.wait import wait_until
from zerknij.platform.microphone import Microphone, MicrophoneError
from zerknij.platform.windows.microphone import BURST_S, THREAD_NAME, WindowsMicrophone

pytestmark = pytest.mark.windows_only

NO_DEVICE = "Mikrofon: brak urządzenia"
QUIET_S = 0.2  # comfortably longer than a burst
CAPTURE, RENDER = "eCapture", "eRender"
CONSOLE, MULTIMEDIA, COMMUNICATIONS = "eConsole", "eMultimedia", "eCommunications"


def _from_pool_thread(call: Callable[[], object]) -> None:
    thread = threading.Thread(target=call, name="Dummy-pool")
    thread.start()
    thread.join()


class _Watchable:
    """Registration bookkeeping of a fake; records the threads that call it."""

    def __init__(self) -> None:
        self.threads: set[str] = set()
        self.callback: Callable[..., None] | None = None
        self.watches = 0
        self.unwatches = 0
        self.error: Exception | None = None
        self.watch_error: Exception | None = None

    def _call(self) -> None:
        self.threads.add(threading.current_thread().name)
        if self.error is not None:
            raise self.error

    def _watch(self, callback: Callable[..., None]) -> None:
        self._call()
        if self.watch_error is not None:
            raise self.watch_error
        self.callback = callback
        self.watches += 1

    def unwatch(self) -> None:
        self._call()
        self.callback = None
        self.unwatches += 1

    @property
    def watched(self) -> bool:
        return self.callback is not None


class FakeEndpoint(_Watchable):
    """A default capture endpoint."""

    def __init__(self, name: str = "Mikrofon (SM100K)", *, muted: bool = False) -> None:
        super().__init__()
        self._name = name
        self.muted = muted

    def name(self) -> str:
        self._call()
        return self._name

    def get_mute(self) -> bool:
        self._call()
        return self.muted

    def set_mute(self, muted: bool) -> None:
        self._call()
        self.muted = muted

    def watch(self, on_volume: Callable[[], None]) -> None:
        self._watch(on_volume)

    def fire_volume(self, times: int = 1) -> None:
        """`on_notify` from a pool thread, `times` in a row."""
        callback = self.callback
        assert callback is not None
        _from_pool_thread(lambda: [callback() for _ in range(times)])


class FakeNotifier(_Watchable):
    """Default-device notifications on an enumerator of their own."""

    def __init__(self) -> None:
        super().__init__()
        self.created = 0

    def __call__(self) -> "FakeNotifier":  # the notifier factory
        self.created += 1
        self.threads.add(threading.current_thread().name)
        return self

    def watch(self, on_default_device: Callable[[str, str], None]) -> None:
        self._watch(on_default_device)

    def fire(self, flow: str = CAPTURE, *roles: str) -> None:
        """`on_default_device_changed` from a pool thread, once per role (Windows sends one
        notification per role it changes; Settings changes eConsole and eMultimedia)."""
        callback = self.callback
        assert callback is not None
        for role in roles or (CONSOLE, MULTIMEDIA):
            _from_pool_thread(lambda role=role: callback(flow, role))


class FakeFactory:
    """Hands out the given endpoints in order (`None` means no default capture device); the
    last one stays."""

    def __init__(self, *endpoints: FakeEndpoint | None) -> None:
        self._endpoints = list(endpoints)
        self.calls = 0
        self.threads: set[str] = set()
        self.error: Exception | None = None

    def __call__(self) -> FakeEndpoint | None:
        self.calls += 1
        self.threads.add(threading.current_thread().name)
        if self.error is not None:
            raise self.error
        if len(self._endpoints) > 1:
            return self._endpoints.pop(0)
        return self._endpoints[0]


def _microphone(factory: FakeFactory, notifier: FakeNotifier | None = None) -> WindowsMicrophone:
    return WindowsMicrophone(endpoint_factory=factory, notifier_factory=notifier or FakeNotifier())


def _com_threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == THREAD_NAME]


@pytest.fixture(autouse=True)
def no_leaked_com_thread() -> object:
    yield
    assert _com_threads() == []


async def _no_change(changes: object) -> None:
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(QUIET_S):
            await anext(changes)  # type: ignore[call-overload]


async def _change(changes: object) -> None:
    async with asyncio.timeout(2):
        await anext(changes)  # type: ignore[call-overload]


def test_is_a_microphone() -> None:
    microphone: Microphone = _microphone(FakeFactory(FakeEndpoint()))
    assert microphone is not None


async def test_default_source_name() -> None:
    endpoint = FakeEndpoint("Mikrofon (SM100K)")
    factory = FakeFactory(endpoint)
    notifier = FakeNotifier()
    microphone = _microphone(factory, notifier)
    assert await microphone.default_source() == "Mikrofon (SM100K)"
    # The endpoint lives on the COM thread only; a call without a watch needs no notifier.
    assert factory.threads == {THREAD_NAME}
    assert endpoint.threads == {THREAD_NAME}
    assert notifier.created == 0


async def test_mute_unmute_toggle() -> None:
    endpoint = FakeEndpoint(muted=False)
    microphone = _microphone(FakeFactory(endpoint))
    await microphone.set_muted(True)
    assert endpoint.muted is True
    assert await microphone.is_muted() is True
    await microphone.set_muted(False)
    assert await microphone.is_muted() is False
    await microphone.set_muted("toggle")
    assert endpoint.muted is True
    await microphone.set_muted("toggle")
    assert await microphone.is_muted() is False
    assert endpoint.threads == {THREAD_NAME}


async def test_calls_share_the_endpoint_while_watching() -> None:
    endpoint = FakeEndpoint()
    factory = FakeFactory(endpoint)
    microphone = _microphone(factory)
    async with microphone.changes():
        await microphone.default_source()
        await microphone.set_muted(True)
        assert await microphone.is_muted() is True
        assert len(_com_threads()) == 1
    assert factory.calls == 1


async def test_changes_yield_once_per_burst() -> None:
    endpoint = FakeEndpoint()
    notifier = FakeNotifier()
    microphone = _microphone(FakeFactory(endpoint), notifier)
    async with microphone.changes() as changes:
        assert endpoint.watched
        assert notifier.watched
        assert notifier.threads == {THREAD_NAME}
        await _no_change(changes)
        endpoint.fire_volume(times=5)
        await _change(changes)
        await _no_change(changes)  # the other four were in the same burst
        endpoint.fire_volume()
        await _change(changes)
        await _no_change(changes)


async def test_burst_spans_the_coalescing_window() -> None:
    endpoint = FakeEndpoint()
    microphone = _microphone(FakeFactory(endpoint))
    async with microphone.changes() as changes:
        endpoint.fire_volume()
        await asyncio.sleep(BURST_S / 5)
        endpoint.fire_volume()  # within the window: the same change
        await _change(changes)
        await _no_change(changes)


async def test_waiting_interrupted_keeps_the_change() -> None:
    endpoint = FakeEndpoint()
    microphone = _microphone(FakeFactory(endpoint))
    async with microphone.changes() as changes:
        endpoint.fire_volume()
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(BURST_S / 5):  # interrupted inside the window
                await anext(changes)
        await _change(changes)


async def test_default_device_change_reacquires() -> None:
    first = FakeEndpoint("Mikrofon (SM100K)")
    second = FakeEndpoint("Zestaw słuchawkowy", muted=True)
    factory = FakeFactory(first, second)
    notifier = FakeNotifier()
    microphone = _microphone(factory, notifier)
    async with microphone.changes() as changes:
        assert await microphone.default_source() == "Mikrofon (SM100K)"
        notifier.fire(CAPTURE, CONSOLE, MULTIMEDIA, COMMUNICATIONS)
        await _change(changes)
        assert await microphone.default_source() == "Zestaw słuchawkowy"
        assert await microphone.is_muted() is True
        # One re-acquisition for the three roles: only eMultimedia's counts.
        assert factory.calls == 2
        assert (first.watches, first.unwatches) == (1, 1)
        assert second.watched
        assert (notifier.watches, notifier.unwatches) == (1, 0)  # the notifier stays
        second.fire_volume()  # the new endpoint's mute notifications are watched
        await _change(changes)
    assert factory.threads == {THREAD_NAME}
    assert second.threads == {THREAD_NAME}


@pytest.mark.parametrize(
    ("flow", "role"),
    [(RENDER, MULTIMEDIA), (RENDER, CONSOLE), (CAPTURE, CONSOLE), (CAPTURE, COMMUNICATIONS)],
)
async def test_other_default_device_changes_are_ignored(flow: str, role: str) -> None:
    endpoint = FakeEndpoint()
    factory = FakeFactory(endpoint)
    notifier = FakeNotifier()
    microphone = _microphone(factory, notifier)
    async with microphone.changes() as changes:
        notifier.fire(flow, role)
        await _no_change(changes)
        assert factory.calls == 1
        assert endpoint.unwatches == 0


async def test_no_device_error() -> None:
    notifier = FakeNotifier()
    microphone = _microphone(FakeFactory(None), notifier)
    for call in (
        microphone.default_source(),
        microphone.is_muted(),
        microphone.set_muted(True),
        microphone.set_muted("toggle"),
    ):
        with pytest.raises(MicrophoneError) as excinfo:
            await call
        assert excinfo.value.message == NO_DEVICE
        assert excinfo.value.missing is False
    with pytest.raises(MicrophoneError, match=NO_DEVICE):
        async with microphone.changes():
            pytest.fail("entered without a device")
    assert not notifier.watched


async def test_device_plugged_after_no_device() -> None:
    endpoint = FakeEndpoint("Zestaw słuchawkowy")
    microphone = _microphone(FakeFactory(None, endpoint))
    with pytest.raises(MicrophoneError, match=NO_DEVICE):
        await microphone.default_source()
    assert await microphone.default_source() == "Zestaw słuchawkowy"


async def test_device_gone_while_watching_then_plugged_in() -> None:
    first = FakeEndpoint("Mikrofon (SM100K)")
    second = FakeEndpoint("Zestaw słuchawkowy", muted=True)
    # The re-acquisition after the unplug and the read after it find no device.
    factory = FakeFactory(first, None, None, second)
    notifier = FakeNotifier()
    microphone = _microphone(factory, notifier)
    async with microphone.changes() as changes:
        notifier.fire()  # unplugged: no default capture device left
        await _change(changes)
        await wait_until(lambda: not first.watched)
        with pytest.raises(MicrophoneError, match=NO_DEVICE):
            await microphone.default_source()
        # Without an endpoint the notifier still watches: plugging a device in wakes the watch
        # and moves the volume callback to it, with no read in between.
        assert notifier.watched
        notifier.fire()
        await _change(changes)
        await wait_until(lambda: second.watched)
        second.fire_volume()
        await _change(changes)
        assert await microphone.default_source() == "Zestaw słuchawkowy"
    assert (notifier.watches, notifier.unwatches) == (1, 1)
    assert not second.watched


async def test_errors_carry_only_the_class_name() -> None:
    factory = FakeFactory(FakeEndpoint())
    factory.error = OSError("Tajny błąd urządzenia")
    notifier = FakeNotifier()
    microphone = _microphone(factory, notifier)
    with pytest.raises(MicrophoneError) as excinfo:
        await microphone.default_source()
    assert excinfo.value.message == "Mikrofon: OSError"
    assert "Tajny" not in str(excinfo.value)
    with pytest.raises(MicrophoneError, match=r"^Mikrofon: OSError$"):
        async with microphone.changes():
            pytest.fail("entered without an endpoint")
    assert not notifier.watched


async def test_failed_call_rewatches_at_once() -> None:
    first = FakeEndpoint("Mikrofon (SM100K)")
    second = FakeEndpoint("Mikrofon (SM100K)", muted=True)
    microphone = _microphone(FakeFactory(first, second))
    async with microphone.changes() as changes:
        first.error = RuntimeError("AUDCLNT_E_DEVICE_INVALIDATED")
        with pytest.raises(MicrophoneError, match=r"^Mikrofon: RuntimeError$"):
            await microphone.is_muted()
        # Re-acquired and watched without waiting for the next read.
        await wait_until(lambda: second.watched)
        second.fire_volume()
        await _change(changes)
        assert await microphone.is_muted() is True


async def test_failed_volume_registration_rolls_back_the_notifier() -> None:
    endpoint = FakeEndpoint()
    endpoint.watch_error = OSError("RegisterControlChangeNotify")
    notifier = FakeNotifier()
    microphone = _microphone(FakeFactory(endpoint), notifier)
    with pytest.raises(MicrophoneError, match=r"^Mikrofon: OSError$"):
        async with microphone.changes():
            pytest.fail("entered without a volume callback")
    assert (notifier.watches, notifier.unwatches) == (1, 1)


async def test_failed_notifier_registration_registers_nothing() -> None:
    endpoint = FakeEndpoint()
    notifier = FakeNotifier()
    notifier.watch_error = OSError("RegisterEndpointNotificationCallback")
    microphone = _microphone(FakeFactory(endpoint), notifier)
    with pytest.raises(MicrophoneError, match=r"^Mikrofon: OSError$"):
        async with microphone.changes():
            pytest.fail("entered without a notifier")
    assert endpoint.watches == 0


async def test_context_exit_unregisters() -> None:
    endpoint = FakeEndpoint()
    notifier = FakeNotifier()
    microphone = _microphone(FakeFactory(endpoint), notifier)
    async with microphone.changes():
        assert endpoint.watched
        assert notifier.watched
        on_volume = endpoint.callback
        on_default_device = notifier.callback
    assert (endpoint.watches, endpoint.unwatches) == (1, 1)
    assert (notifier.watches, notifier.unwatches) == (1, 1)
    assert endpoint.threads == {THREAD_NAME}
    assert notifier.threads == {THREAD_NAME}
    assert _com_threads() == []
    # A late notification from a pool thread (already in flight at the exit) is harmless.
    assert on_volume is not None and on_default_device is not None
    _from_pool_thread(on_volume)
    _from_pool_thread(lambda: on_default_device(CAPTURE, MULTIMEDIA))
    await asyncio.sleep(QUIET_S)


async def test_context_exit_without_a_device_unregisters_the_notifier() -> None:
    notifier = FakeNotifier()
    microphone = _microphone(FakeFactory(FakeEndpoint(), None), notifier)
    async with microphone.changes() as changes:
        notifier.fire()  # the device is gone
        await _change(changes)
    assert (notifier.watches, notifier.unwatches) == (1, 1)


async def test_context_exit_on_error_unregisters() -> None:
    endpoint = FakeEndpoint()
    notifier = FakeNotifier()
    microphone = _microphone(FakeFactory(endpoint), notifier)
    with pytest.raises(ValueError):
        async with microphone.changes():
            raise ValueError("boom")
    assert (endpoint.watches, endpoint.unwatches) == (1, 1)
    assert (notifier.watches, notifier.unwatches) == (1, 1)


async def test_cancelled_watch_unregisters() -> None:
    endpoint = FakeEndpoint()
    notifier = FakeNotifier()
    microphone = _microphone(FakeFactory(endpoint), notifier)

    async def watch() -> None:
        async with microphone.changes() as changes:
            await anext(changes)

    task = asyncio.create_task(watch())
    await wait_until(lambda: endpoint.watched)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (endpoint.watches, endpoint.unwatches) == (1, 1)
    assert (notifier.watches, notifier.unwatches) == (1, 1)
    assert _com_threads() == []


async def test_two_watches_share_one_thread() -> None:
    endpoint = FakeEndpoint()
    notifier = FakeNotifier()
    microphone = _microphone(FakeFactory(endpoint), notifier)
    async with microphone.changes() as outer:
        async with microphone.changes() as inner:
            assert len(_com_threads()) == 1
            endpoint.fire_volume()
            await _change(inner)
            await _change(outer)
        assert endpoint.watched  # the outer watch goes on
        assert notifier.watched
        endpoint.fire_volume()
        await _change(outer)
    assert not endpoint.watched
    assert (notifier.watches, notifier.unwatches) == (1, 1)
