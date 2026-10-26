"""Microphone on Windows (`WindowsMicrophone`) on a fake capture endpoint.

The COM thread is real; the endpoint factory and its endpoints are fakes with the adapter's
endpoint shape (`name`, `get_mute`, `set_mute`, `watch`, `unwatch`). Notifications come from
threads of their own, as Core Audio calls its callbacks on COM pool threads.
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


class FakeEndpoint:
    """A default capture endpoint; records the threads that call it."""

    def __init__(self, name: str = "Mikrofon (SM100K)", *, muted: bool = False) -> None:
        self._name = name
        self.muted = muted
        self.threads: set[str] = set()
        self.on_volume: Callable[[], None] | None = None
        self.on_default_device: Callable[[str], None] | None = None
        self.watches = 0
        self.unwatches = 0
        self.error: Exception | None = None

    def _call(self) -> None:
        self.threads.add(threading.current_thread().name)
        if self.error is not None:
            raise self.error

    def name(self) -> str:
        self._call()
        return self._name

    def get_mute(self) -> bool:
        self._call()
        return self.muted

    def set_mute(self, muted: bool) -> None:
        self._call()
        self.muted = muted

    def watch(
        self, on_volume: Callable[[], None], on_default_device: Callable[[str], None]
    ) -> None:
        self._call()
        self.on_volume = on_volume
        self.on_default_device = on_default_device
        self.watches += 1

    def unwatch(self) -> None:
        self._call()
        self.on_volume = None
        self.on_default_device = None
        self.unwatches += 1

    @property
    def watched(self) -> bool:
        return self.on_volume is not None

    def fire_volume(self, times: int = 1) -> None:
        """`on_notify` from a pool thread, `times` in a row."""
        callback = self.on_volume
        assert callback is not None
        _from_pool_thread(lambda: [callback() for _ in range(times)])

    def fire_default_device(self, flow: str = "eCapture") -> None:
        """`on_default_device_changed` from a pool thread."""
        callback = self.on_default_device
        assert callback is not None
        _from_pool_thread(lambda: callback(flow))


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


def _from_pool_thread(call: Callable[[], object]) -> None:
    thread = threading.Thread(target=call, name="Dummy-pool")
    thread.start()
    thread.join()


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


def test_is_a_microphone() -> None:
    microphone: Microphone = WindowsMicrophone(endpoint_factory=FakeFactory(FakeEndpoint()))
    assert microphone is not None


async def test_default_source_name() -> None:
    endpoint = FakeEndpoint("Mikrofon (SM100K)")
    factory = FakeFactory(endpoint)
    microphone = WindowsMicrophone(endpoint_factory=factory)
    assert await microphone.default_source() == "Mikrofon (SM100K)"
    # The endpoint lives on the COM thread only.
    assert factory.threads == {THREAD_NAME}
    assert endpoint.threads == {THREAD_NAME}


async def test_mute_unmute_toggle() -> None:
    endpoint = FakeEndpoint(muted=False)
    microphone = WindowsMicrophone(endpoint_factory=FakeFactory(endpoint))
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
    microphone = WindowsMicrophone(endpoint_factory=factory)
    async with microphone.changes():
        await microphone.default_source()
        await microphone.set_muted(True)
        assert await microphone.is_muted() is True
        assert len(_com_threads()) == 1
    assert factory.calls == 1


async def test_changes_yield_once_per_burst() -> None:
    endpoint = FakeEndpoint()
    microphone = WindowsMicrophone(endpoint_factory=FakeFactory(endpoint))
    async with microphone.changes() as changes:
        assert endpoint.watched
        await _no_change(changes)
        endpoint.fire_volume(times=5)
        async with asyncio.timeout(2):
            await anext(changes)
        await _no_change(changes)  # the other four were in the same burst
        endpoint.fire_volume()
        async with asyncio.timeout(2):
            await anext(changes)
        await _no_change(changes)


async def test_burst_spans_the_coalescing_window() -> None:
    endpoint = FakeEndpoint()
    microphone = WindowsMicrophone(endpoint_factory=FakeFactory(endpoint))
    async with microphone.changes() as changes:
        endpoint.fire_volume()
        await asyncio.sleep(BURST_S / 5)
        endpoint.fire_volume()  # within the window: the same change
        async with asyncio.timeout(2):
            await anext(changes)
        await _no_change(changes)


async def test_waiting_interrupted_keeps_the_change() -> None:
    endpoint = FakeEndpoint()
    microphone = WindowsMicrophone(endpoint_factory=FakeFactory(endpoint))
    async with microphone.changes() as changes:
        endpoint.fire_volume()
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(BURST_S / 5):  # interrupted inside the window
                await anext(changes)
        async with asyncio.timeout(2):
            await anext(changes)


async def test_default_device_change_reacquires() -> None:
    first = FakeEndpoint("Mikrofon (SM100K)")
    second = FakeEndpoint("Zestaw słuchawkowy", muted=True)
    factory = FakeFactory(first, second)
    microphone = WindowsMicrophone(endpoint_factory=factory)
    async with microphone.changes() as changes:
        assert await microphone.default_source() == "Mikrofon (SM100K)"
        first.fire_default_device("eCapture")
        async with asyncio.timeout(2):
            await anext(changes)
        assert await microphone.default_source() == "Zestaw słuchawkowy"
        assert await microphone.is_muted() is True
        assert (first.watches, first.unwatches) == (1, 1)
        assert second.watched
        second.fire_volume()  # the new endpoint's mute notifications are watched
        async with asyncio.timeout(2):
            await anext(changes)
    assert factory.threads == {THREAD_NAME}
    assert second.threads == {THREAD_NAME}


async def test_render_device_change_is_ignored() -> None:
    endpoint = FakeEndpoint()
    factory = FakeFactory(endpoint)
    microphone = WindowsMicrophone(endpoint_factory=factory)
    async with microphone.changes() as changes:
        endpoint.fire_default_device("eRender")
        await _no_change(changes)
        assert factory.calls == 1
        assert endpoint.unwatches == 0


async def test_no_device_error() -> None:
    microphone = WindowsMicrophone(endpoint_factory=FakeFactory(None))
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


async def test_device_plugged_after_no_device() -> None:
    endpoint = FakeEndpoint("Zestaw słuchawkowy")
    microphone = WindowsMicrophone(endpoint_factory=FakeFactory(None, endpoint))
    with pytest.raises(MicrophoneError, match=NO_DEVICE):
        await microphone.default_source()
    assert await microphone.default_source() == "Zestaw słuchawkowy"


async def test_device_gone_while_watching_recovers() -> None:
    first = FakeEndpoint("Mikrofon (SM100K)")
    second = FakeEndpoint("Zestaw słuchawkowy")
    # The re-acquisition after the change and the first read find no device, the next read does.
    microphone = WindowsMicrophone(endpoint_factory=FakeFactory(first, None, None, second))
    async with microphone.changes() as changes:
        first.fire_default_device()  # unplugged: no default capture device left
        async with asyncio.timeout(2):
            await anext(changes)
        with pytest.raises(MicrophoneError, match=NO_DEVICE):
            await microphone.default_source()
        # The next read (a check read or the next change) finds the new device and watches it.
        assert await microphone.default_source() == "Zestaw słuchawkowy"
        assert second.watched
        assert not first.watched


async def test_errors_carry_only_the_class_name() -> None:
    factory = FakeFactory(FakeEndpoint())
    factory.error = OSError("Tajny błąd urządzenia")
    microphone = WindowsMicrophone(endpoint_factory=factory)
    with pytest.raises(MicrophoneError) as excinfo:
        await microphone.default_source()
    assert excinfo.value.message == "Mikrofon: OSError"
    assert "Tajny" not in str(excinfo.value)
    with pytest.raises(MicrophoneError, match=r"^Mikrofon: OSError$"):
        async with microphone.changes():
            pytest.fail("entered without an endpoint")


async def test_failed_call_reacquires_the_endpoint() -> None:
    first = FakeEndpoint("Mikrofon (SM100K)")
    second = FakeEndpoint("Mikrofon (SM100K)", muted=True)
    microphone = WindowsMicrophone(endpoint_factory=FakeFactory(first, second))
    async with microphone.changes():
        first.error = RuntimeError("AUDCLNT_E_DEVICE_INVALIDATED")
        with pytest.raises(MicrophoneError, match=r"^Mikrofon: RuntimeError$"):
            await microphone.is_muted()
        assert await microphone.is_muted() is True
        assert second.watched


async def test_context_exit_unregisters() -> None:
    endpoint = FakeEndpoint()
    microphone = WindowsMicrophone(endpoint_factory=FakeFactory(endpoint))
    async with microphone.changes():
        assert endpoint.watched
        on_volume = endpoint.on_volume
        on_default_device = endpoint.on_default_device
    assert (endpoint.watches, endpoint.unwatches) == (1, 1)
    assert not endpoint.watched
    assert endpoint.threads == {THREAD_NAME}
    assert _com_threads() == []
    # A late notification from a pool thread (already in flight at the exit) is harmless.
    assert on_volume is not None and on_default_device is not None
    _from_pool_thread(on_volume)
    _from_pool_thread(lambda: on_default_device("eCapture"))
    await asyncio.sleep(QUIET_S)


async def test_context_exit_on_error_unregisters() -> None:
    endpoint = FakeEndpoint()
    microphone = WindowsMicrophone(endpoint_factory=FakeFactory(endpoint))
    with pytest.raises(ValueError):
        async with microphone.changes():
            raise ValueError("boom")
    assert (endpoint.watches, endpoint.unwatches) == (1, 1)


async def test_cancelled_watch_unregisters() -> None:
    endpoint = FakeEndpoint()
    microphone = WindowsMicrophone(endpoint_factory=FakeFactory(endpoint))

    async def watch() -> None:
        async with microphone.changes() as changes:
            await anext(changes)

    task = asyncio.create_task(watch())
    await wait_until(lambda: endpoint.watched)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (endpoint.watches, endpoint.unwatches) == (1, 1)
    assert _com_threads() == []


async def test_two_watches_share_one_thread() -> None:
    endpoint = FakeEndpoint()
    microphone = WindowsMicrophone(endpoint_factory=FakeFactory(endpoint))
    async with microphone.changes() as outer:
        async with microphone.changes() as inner:
            assert len(_com_threads()) == 1
            endpoint.fire_volume()
            async with asyncio.timeout(2):
                await anext(inner)
            async with asyncio.timeout(2):
                await anext(outer)
        assert endpoint.watched  # the outer watch goes on
        endpoint.fire_volume()
        async with asyncio.timeout(2):
            await anext(outer)
    assert not endpoint.watched
